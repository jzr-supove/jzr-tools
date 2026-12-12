"""An in-memory stand-in for the Windows registry, used by the menu tests.

Paths are relative to HKEY_CURRENT_USER, with backslashes, for example
``Software\\Classes\\SystemFileAssociations\\.png\\shell\\jzr``. The default
value of a key is the value named ``""``. Nothing here touches the real
registry.
"""

from __future__ import annotations

BASE = r"Software\Classes\SystemFileAssociations"


def norm(path: str) -> str:
    return "\\".join(part for part in path.replace("/", "\\").split("\\") if part)


class FakeRegistry:
    def __init__(self) -> None:
        self.keys: dict[str, dict[str, str]] = {}

    def create_key(self, path: str) -> None:
        parts = norm(path).split("\\")
        for i in range(1, len(parts) + 1):
            self.keys.setdefault("\\".join(parts[:i]), {})

    def set_value(self, path: str, name: str, value: str) -> None:
        self.create_key(path)
        self.keys[norm(path)][name] = value

    def get_value(self, path: str, name: str) -> str | None:
        return self.keys.get(norm(path), {}).get(name)

    def subkeys(self, path: str) -> list[str]:
        prefix = norm(path) + "\\"
        found = {
            key[len(prefix) :].split("\\", 1)[0] for key in self.keys if key.startswith(prefix)
        }
        return sorted(found)

    def delete_tree(self, path: str) -> None:
        root = norm(path)
        for key in [k for k in self.keys if k == root or k.startswith(root + "\\")]:
            del self.keys[key]

    # Helpers for the tests, not part of the registry interface.

    def exists(self, path: str) -> bool:
        return norm(path) in self.keys

    def jzr_key(self, ext: str) -> str:
        return f"{BASE}\\{ext}\\shell\\jzr"

    def put_jzr(self, ext: str, verb: str = "jzr") -> None:
        self.set_value(self.jzr_key(ext), "MUIVerb", verb)

    def snapshot(self) -> dict[str, dict[str, str]]:
        return {key: dict(values) for key, values in self.keys.items()}
