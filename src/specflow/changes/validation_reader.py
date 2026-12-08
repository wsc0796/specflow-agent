"""Fixed trusted child: read only; never import/execute delivery or spawn children."""

import hashlib
import json
import os
import sys
from pathlib import Path


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    expected = json.load(sys.stdin)
    seen = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ValueError("Linked delivery entry")
        for name in files:
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            data = path.read_bytes()
            seen[relative] = hashlib.sha256(data).hexdigest()
            if relative in expected["changed_paths"]:
                text = data.decode("utf-8")
                if "\x00" in text:
                    raise ValueError("Non-text change")
                if path.suffix.lower() == ".json":
                    json.loads(text)
    passed = seen == expected["files"]
    print(
        json.dumps(
            {
                "schema_version": "trusted-document-validation.v1",
                "passed": passed,
                "file_count": len(seen),
                "changed_count": len(expected["changed_paths"]),
                "checks": ["complete_manifest_sha256", "changed_utf8_text", "changed_json_syntax"],
            }
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"passed": False, "error": type(error).__name__}))
        raise SystemExit(1) from None
