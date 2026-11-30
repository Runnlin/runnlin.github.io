#!/usr/bin/env python3
"""
Sync public notes from Notion (child pages and/or child databases under NOTION_PARENT_PAGE_ID)
into static Markdown files (notes/notion-<id>.md) and update notes/manifest.json.
Uses Python standard library only (zero external dependencies).
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

ROOT = Path(__file__).resolve().parent.parent
NOTES_DIR = ROOT / "notes"
MANIFEST_PATH = NOTES_DIR / "manifest.json"


def notion_request(path: str, token: str, method: str = "GET", body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = f"{NOTION_API_BASE}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def plain_text(rich_texts: Any) -> str:
    if not isinstance(rich_texts, list):
        return ""
    return "".join(rt.get("plain_text", "") for rt in rich_texts)


def rich_text_to_md(rich_texts: Any) -> str:
    if not isinstance(rich_texts, list):
        return ""
    out: List[str] = []
    for rt in rich_texts:
        txt = rt.get("plain_text", "")
        if not txt:
            continue
        ann = rt.get("annotations") or {}
        if ann.get("code"):
            txt = f"`{txt}`"
        if ann.get("bold"):
            txt = f"**{txt}**"
        if ann.get("italic"):
            txt = f"*{txt}*"
        if ann.get("strikethrough"):
            txt = f"~~{txt}~~"
        href = rt.get("href")
        if href:
            txt = f"[{txt}]({href})"
        out.append(txt)
    return "".join(out)


def block_to_md(block: Dict[str, Any], indent: str = "") -> str:
    btype = block.get("type", "")
    val = block.get(btype) or {}
    if btype == "paragraph":
        return f"{indent}{rich_text_to_md(val.get('rich_text'))}\n"
    if btype == "heading_1":
        return f"# {rich_text_to_md(val.get('rich_text'))}\n"
    if btype == "heading_2":
        return f"## {rich_text_to_md(val.get('rich_text'))}\n"
    if btype == "heading_3":
        return f"### {rich_text_to_md(val.get('rich_text'))}\n"
    if btype == "bulleted_list_item":
        return f"{indent}- {rich_text_to_md(val.get('rich_text'))}"
    if btype == "numbered_list_item":
        return f"{indent}1. {rich_text_to_md(val.get('rich_text'))}"
    if btype == "to_do":
        mark = "x" if val.get("checked") else " "
        return f"{indent}- [{mark}] {rich_text_to_md(val.get('rich_text'))}"
    if btype == "quote":
        return f"{indent}> {rich_text_to_md(val.get('rich_text'))}\n"
    if btype == "callout":
        icon = (val.get("icon") or {}).get("emoji", "💡")
        return f"> {icon} {rich_text_to_md(val.get('rich_text'))}\n"
    if btype == "code":
        lang = val.get("language") or ""
        if lang == "plain text":
            lang = ""
        return f"```{lang}\n{plain_text(val.get('rich_text'))}\n```\n"
    if btype == "divider":
        return "---\n"
    if btype == "image":
        img_url = (val.get("external") or {}).get("url") if val.get("type") == "external" else (val.get("file") or {}).get("url")
        cap = plain_text(val.get("caption")) or "image"
        return f"![{cap}]({img_url})\n" if img_url else ""
    if "rich_text" in val:
        return f"{indent}{rich_text_to_md(val.get('rich_text'))}\n"
    return ""


def fetch_blocks_markdown(block_id: str, token: str, depth: int = 0) -> str:
    cursor: Optional[str] = None
    lines: List[str] = []
    while True:
        qs = f"?page_size=100&start_cursor={urllib.parse.quote(cursor)}" if cursor else "?page_size=100"
        data = notion_request(f"/blocks/{block_id}/children{qs}", token)
        for blk in data.get("results", []):
            md = block_to_md(blk, "  " * depth)
            if md:
                lines.append(md)
            if blk.get("has_children") and depth < 2 and blk.get("type") not in ("child_page", "child_database"):
                sub = fetch_blocks_markdown(blk["id"], token, depth + 1)
                if sub:
                    lines.append(sub)
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return "\n".join(lines).strip() + "\n"


def extract_page_meta(page: Dict[str, Any]) -> Tuple[str, List[str], str, bool]:
    props = page.get("properties") or {}
    title = "Untitled"
    tags: List[str] = []
    preview = ""
    published = True

    for key, p in props.items():
        ptype = p.get("type")
        if ptype == "title":
            title = plain_text(p.get("title")) or "Untitled"
        elif ptype == "multi_select" and key.lower() in ("tags", "tag", "标签", "分类"):
            tags.extend(o.get("name", "") for o in (p.get("multi_select") or []) if o.get("name"))
        elif ptype == "select" and key.lower() in ("tag", "category", "分类") and p.get("select"):
            tags.append(p["select"]["name"])
        elif ptype == "rich_text" and key.lower() in ("summary", "preview", "description", "摘要"):
            preview = plain_text(p.get("rich_text"))
        elif ptype == "checkbox" and key.lower() in ("published", "public", "公开"):
            published = bool(p.get("checkbox"))

    if not tags:
        # Fallback: pick first multi_select if property wasn't named Tags
        for p in props.values():
            if p.get("type") == "multi_select":
                tags = [o.get("name", "") for o in (p.get("multi_select") or []) if o.get("name")]
                if tags:
                    break
    if not tags:
        tags = ["Notion"]

    return title, tags, preview, published


def format_size(byte_len: int) -> str:
    if byte_len < 1024:
        return f"{byte_len} B"
    return f"{byte_len / 1024:.1f} KB"


def make_preview(md_body: str, explicit_preview: str) -> str:
    if explicit_preview:
        return explicit_preview[:180]
    cleaned = re.sub(r"```[\s\S]*?```", "", md_body)
    cleaned = re.sub(r"[#>*`\[\]!_\-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return (cleaned[:140] + "...") if len(cleaned) > 140 else (cleaned or "Notion 同步笔记")


def collect_notion_pages(token: str, parent_page_id: str, database_id: str) -> List[Dict[str, Any]]:
    collected: List[Dict[str, Any]] = []

    if database_id:
        data = notion_request(
            f"/databases/{database_id}/query",
            token,
            method="POST",
            body={"sorts": [{"timestamp": "last_edited_time", "direction": "descending"}], "page_size": 50},
        )
        for page in data.get("results", []):
            title, tags, preview, published = extract_page_meta(page)
            if published:
                collected.append(
                    {
                        "id": page["id"],
                        "title": title,
                        "tags": tags,
                        "preview": preview,
                        "createdAt": page.get("last_edited_time") or page.get("created_time"),
                    }
                )

    if parent_page_id:
        children = notion_request(f"/blocks/{parent_page_id}/children?page_size=100", token)
        for blk in children.get("results", []):
            btype = blk.get("type")
            if btype == "child_page":
                page_id = blk["id"]
                page_obj = notion_request(f"/pages/{page_id}", token)
                title, tags, preview, published = extract_page_meta(page_obj)
                if published:
                    collected.append(
                        {
                            "id": page_id,
                            "title": title or (blk.get("child_page") or {}).get("title") or "Untitled",
                            "tags": tags,
                            "preview": preview,
                            "createdAt": page_obj.get("last_edited_time") or page_obj.get("created_time"),
                        }
                    )
            elif btype == "child_database":
                db_id = blk["id"]
                db_data = notion_request(
                    f"/databases/{db_id}/query",
                    token,
                    method="POST",
                    body={"sorts": [{"timestamp": "last_edited_time", "direction": "descending"}], "page_size": 50},
                )
                for page in db_data.get("results", []):
                    title, tags, preview, published = extract_page_meta(page)
                    if published:
                        collected.append(
                            {
                                "id": page["id"],
                                "title": title,
                                "tags": tags,
                                "preview": preview,
                                "createdAt": page.get("last_edited_time") or page.get("created_time"),
                            }
                        )

    # Deduplicate by id preserving order
    seen = set()
    unique: List[Dict[str, Any]] = []
    for item in collected:
        if item["id"] not in seen:
            seen.add(item["id"])
            unique.append(item)
    return unique


def main() -> None:
    token = os.environ.get("NOTION_TOKEN", "").strip()
    parent_page_id = os.environ.get("NOTION_PARENT_PAGE_ID", "").strip()
    database_id = os.environ.get("NOTION_DATABASE_ID", "").strip()

    if not token:
        raise SystemExit("NOTION_TOKEN is required")
    if not parent_page_id and not database_id:
        raise SystemExit("NOTION_PARENT_PAGE_ID or NOTION_DATABASE_ID is required")

    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    existing_manifest: List[Dict[str, Any]] = []
    if MANIFEST_PATH.exists():
        existing_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    # Keep non-Notion static notes intact
    static_entries = [e for e in existing_manifest if not str(e.get("filename", "")).startswith("notion-")]

    # Remove stale notion-*.md files before writing fresh ones
    for old_file in NOTES_DIR.glob("notion-*.md"):
        old_file.unlink()

    pages = collect_notion_pages(token, parent_page_id, database_id)
    notion_entries: List[Dict[str, Any]] = []

    for p in pages:
        short_id = p["id"].replace("-", "")[:12]
        filename = f"notion-{short_id}.md"
        md_body = fetch_blocks_markdown(p["id"], token)
        full_md = f"# {p['title']}\n\n{md_body}"
        out_path = NOTES_DIR / filename
        raw_bytes = full_md.encode("utf-8")
        out_path.write_bytes(raw_bytes)

        notion_entries.append(
            {
                "filename": filename,
                "title": p["title"],
                "tags": p["tags"],
                "createdAt": p["createdAt"],
                "size": format_size(len(raw_bytes)),
                "preview": make_preview(md_body, p["preview"]),
            }
        )
        print(f"Synced: {filename} -> {p['title']}")

    merged = notion_entries + static_entries
    merged.sort(key=lambda x: x.get("createdAt", ""), reverse=True)
    MANIFEST_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Sync complete: {len(notion_entries)} Notion note(s), {len(static_entries)} static note(s).")


if __name__ == "__main__":
    main()
