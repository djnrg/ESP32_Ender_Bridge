#!/usr/bin/env bash
set -euo pipefail

# Synchronizes local wiki/ Markdown files to GitHub Wiki (ESP32_Ender_Bridge.wiki.git).
# Prerequisite: initialize the Wiki once via GitHub Web UI ("Create the first page").

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WIKI_SRC="${REPO_ROOT}/wiki"
WIKI_URL="https://github.com/djnrg/ESP32_Ender_Bridge.wiki.git"
TMP_DIR="$(mktemp -d)"

cleanup() {
    rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

if [[ ! -d "${WIKI_SRC}" ]]; then
    echo "Error: ${WIKI_SRC} not found." >&2
    exit 1
fi

echo "Cloning ${WIKI_URL}..."
if ! git clone "${WIKI_URL}" "${TMP_DIR}/wiki_repo"; then
    echo "" >&2
    echo "GitHub Wiki repository is not initialized yet." >&2
    echo "Open https://github.com/djnrg/ESP32_Ender_Bridge/wiki and click 'Create the first page' -> 'Save Page', then re-run this script." >&2
    exit 2
fi

rm -f "${TMP_DIR}/wiki_repo"/*.md
cp "${WIKI_SRC}"/*.md "${TMP_DIR}/wiki_repo/"

cd "${TMP_DIR}/wiki_repo"
git add -A
if git diff --cached --quiet; then
    echo "GitHub Wiki is already up to date."
    exit 0
fi

git commit -m "docs(wiki): publish bilingual PL/EN project wiki (firmware 1.4.1-etap6, plugin v1.5.0)"
git push origin HEAD
echo "GitHub Wiki published successfully!"
