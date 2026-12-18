"""Publish local JSON records atomically while the browser is polling them."""

import json
import os
import time


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary=path.with_suffix(path.suffix+".tmp")
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")
    for attempt in range(10):
        try:
            os.replace(temporary,path)
            return
        except PermissionError:
            # Windows readers can briefly deny replacement of an open record.
            if attempt==9:
                raise
            time.sleep(0.02*(attempt+1))
