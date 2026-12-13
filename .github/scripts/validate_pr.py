#!/usr/bin/env python3
"""Orchestrates PR validation for changed animation folders and produces a
single markdown PR comment covering all of them.

Runs, per changed folder:
  1. validate_animation.py  — structural checks on the *submitted* preview
     (real image, big enough, actually animated if .gif, not blank).
  2. render_preview.py      — renders the *actual* index.html in a headless
     browser and checks that IT produces real, moving output too.

Neither of those can reliably tell whether the submitted preview is a
genuine capture of *this* animation specifically (rather than a plausible
but unrelated fabrication). So this also includes a freshly live-rendered
frame next to the submitted preview in the PR comment using real https://
URLs (GitHub strips data: URI <img> tags from PR comments).

Usage: python validate_pr.py <folders-file> [--live-dir <output-dir>]
Prints the markdown comment body to stdout. Exits 1 if any folder failed
either check (0 otherwise).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# GitHub comment body limit
MAX_COMMENT_CHARS = 65536
LIVE_PREVIEW_PLACEHOLDER = "__LIVE_PREVIEW_BASE__"

try:
    from PIL import Image
except ImportError:
    Image = None


def run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def save_live_preview(src_path, dst_path, max_width=560):
    """Save a crisp, reasonably sized PNG of the live-rendered CI frame."""
    if not os.path.isfile(src_path):
        return False
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    if Image is None:
        shutil.copyfile(src_path, dst_path)
        return True
    im = Image.open(src_path).convert("RGB")
    if im.width > max_width:
        im = im.resize((max_width, round(im.height * max_width / im.width)))
    im.save(dst_path, format="PNG", optimize=True)
    return True


def submitted_preview_name(folder):
    """Return the plain preview filename from manifest.json if it exists."""
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(manifest_path):
        return None
    try:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
    except json.JSONDecodeError:
        return None
    preview = manifest.get("preview", "")
    if (not isinstance(preview, str) or not preview or "/" in preview
            or "\\" in preview or preview.startswith(".")):
        return None
    path = os.path.join(folder, preview)
    return preview if os.path.isfile(path) else None


def process_folder(folder, live_dir, submitted_raw_base):
    name = os.path.basename(folder.rstrip("/"))
    struct_code, struct_output = run(
        ["python3", os.path.join(SCRIPT_DIR, "validate_animation.py"), folder]
    )

    with tempfile.TemporaryDirectory() as render_dir:
        render_code, render_output = run(
            ["python3", os.path.join(SCRIPT_DIR, "render_preview.py"), folder, render_dir]
        )
        live_preview = os.path.join(render_dir, "live_preview.png")
        live_img_html = ""
        if render_code == 0 and os.path.isfile(live_preview):
            safe_name = urllib.parse.quote(name)
            if live_dir:
                out_png = os.path.join(live_dir, f"{name}.png")
                if save_live_preview(live_preview, out_png):
                    live_img_html = (
                        f'<img src="{LIVE_PREVIEW_PLACEHOLDER}/{safe_name}.png" width="280">'
                    )

        preview_file = submitted_preview_name(folder)
        submitted_img_html = ""
        if preview_file and submitted_raw_base:
            url = (
                f"{submitted_raw_base.rstrip('/')}/animations/"
                f"{urllib.parse.quote(name)}/{urllib.parse.quote(preview_file)}"
            )
            submitted_img_html = f'<img src="{url}" width="280">'

        ok = struct_code == 0 and render_code == 0

        lines = [f"### {'✅' if ok else '❌'} `{name}`", ""]
        if struct_code != 0:
            lines.append(f"**Submitted preview failed validation:**\n```\n{struct_output}\n```\n")
        if render_code != 0:
            lines.append(f"**Live render failed validation:**\n```\n{render_output}\n```\n")

        if submitted_img_html or live_img_html:
            lines.append("| Submitted preview | Live-rendered frame (just now, in CI) |")
            lines.append("|---|---|")
            lines.append(f"| {submitted_img_html or '_(none)_'} | {live_img_html or '_(render failed)_'} |")
            lines.append("")
            lines.append(
                "_Compare these two columns before merging — this is the check that "
                "actually verifies the preview shows this animation, not just that it's "
                "a valid image file._"
            )

        return ok, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Validate changed animation folders in a PR.")
    parser.add_argument("folders_file", help="Path to file listing changed animation folders.")
    parser.add_argument(
        "--live-dir",
        default=os.environ.get("LIVE_PREVIEWS_DIR", ""),
        help="Directory to save live preview PNGs.",
    )
    args = parser.parse_args()

    submitted_raw_base = os.environ.get("SUBMITTED_RAW_BASE", "").strip()

    with open(args.folders_file, encoding="utf-8") as f:
        folders = [line.strip() for line in f if line.strip()]

    if not folders:
        print("No `animations/*` folders changed by this PR.")
        sys.exit(0)

    all_ok = True
    sections = []
    for folder in folders:
        ok, section = process_folder(folder, args.live_dir, submitted_raw_base)
        all_ok = all_ok and ok
        sections.append(section)

    header = "## Animation validation" + ("" if all_ok else " — failed")
    body = header + "\n\n" + "\n\n---\n\n".join(sections)

    # Truncate if exceeds GitHub's comment limit
    if len(body) > MAX_COMMENT_CHARS:
        truncated = body[:MAX_COMMENT_CHARS - 200]
        last_sep = truncated.rfind("\n\n---\n\n")
        if last_sep > 0:
            truncated = truncated[:last_sep]
        body = truncated + "\n\n... (comment truncated — exceeds GitHub's 65536 char limit)"

    print(body)
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
