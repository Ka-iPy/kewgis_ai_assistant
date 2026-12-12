"""Valid JSON pages for large tool outputs, scoped to a single assistant request."""

import json


PAGE_TOOL = {
    "type": "function",
    "function": {
        "name": "gaia_result_page",
        "description": "Read more of a previous result in this request using its result_id and next_offset.",
        "parameters": {
            "type": "object",
            "properties": {"result_id": {"type": "string"}, "offset": {"type": "integer"}},
            "required": ["result_id", "offset"],
        },
    },
}


def summary(data):
    if not isinstance(data, dict):
        return {}
    keys = (
        "ok",
        "error",
        "message",
        "status",
        "reason",
        "layer_id",
        "layer_name",
        "layer",
        "count",
        "features",
        "added",
        "path",
        "output_field",
        "units",
        "completed_steps",
        "undo_available",
        "no_detections",
        "measurement_crs",
        "crs",
        "band",
        "algorithm",
    )
    result = {
        key: data[key]
        for key in keys
        if key in data and isinstance(data[key], (str, bool, int, float)) and len(str(data[key])) < 400
    }
    steps = data.get("steps") or data.get("history")
    if isinstance(steps, list):
        outputs = [summary(step.get("result")) for step in steps if isinstance(step, dict)]
        if outputs:
            result["outputs"] = outputs
    return result


class ResultPages:
    def __init__(self, limit):
        self.limit = max(512, limit)
        self.pages = {}

    def encode(self, body):
        if len(body) <= self.limit:
            return body
        key = str(len(self.pages) + 1)
        self.pages[key] = body
        return self.read(key, 0)

    def read(self, key, offset):
        body = self.pages.get(key)
        if not body or type(offset) is not int or not 0 <= offset < len(body):
            return json.dumps({"ok": False, "error": "Invalid result_id or offset"})
        data = json.loads(body)
        page = {
            "ok": isinstance(data, dict) and data.get("ok", False),
            "result_id": key,
            "offset": offset,
            "length": len(body),
            "next_offset": max(1000, len(body)),
        }
        for name, value in summary(data).items():
            if len(json.dumps({**page, name: value})) <= self.limit // 2:
                page[name] = value
        # Find the largest page whose escaped JSON fits, even for non-ASCII input.
        lo, hi = 0, min(self.limit, len(body) - offset)
        while lo < hi:
            size = (lo + hi + 1) // 2
            if (
                len(json.dumps(dict(page, chunk=body[offset : offset + size]), ensure_ascii=False))
                <= self.limit
            ):
                lo = size
            else:
                hi = size - 1
        page["chunk"] = body[offset : offset + lo]
        page["next_offset"] = offset + lo if offset + lo < len(body) else None
        return json.dumps(page, ensure_ascii=False)
