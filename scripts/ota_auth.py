Import("env")
import os
import re

def _read_secret_define(path: str, name: str):
    if not os.path.isfile(path):
        return None
    pattern = re.compile(r'^\s*#define\s+' + re.escape(name) + r'\s+"([^"]*)"')
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = pattern.match(line)
            if m:
                return m.group(1)
    return None

proj_dir = env.subst("$PROJECT_DIR")
secrets_path = os.path.join(proj_dir, "include", "secrets.h")
example_path = os.path.join(proj_dir, "include", "secrets.h.example")

password = (
    _read_secret_define(secrets_path, "OTA_PASSWORD")
    or _read_secret_define(secrets_path, "OCTOPRINT_API_KEY")
    or _read_secret_define(example_path, "OTA_PASSWORD")
    or _read_secret_define(example_path, "OCTOPRINT_API_KEY")
)

if password:
    env.Append(UPLOADERFLAGS=["--auth=" + password])
