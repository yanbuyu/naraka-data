#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《永劫无间》世界观数据一次性清洗脚本（标准 Markdown 相对超链接 + 离线自包含版）

功能：
  1. 自动从 naraka_lore/raw_api/ 读取核心世界观 JSON（忽略 Cocos 引擎冗余文件）。
  2. 自动解析 naraka_lore/raw_hero_bios.json：
     - 彻底剔除官网顶部导航栏与分享按钮噪音；
     - 自动抽取结构化属性（年龄、出生地、身份、喜好食物、讨厌食物、爱好、讨厌、CV）；
     - 自动拆分编号语音台词（01~NN）与长篇背景故事；
     - 自动将正文中出现的英雄与地区替换为通用标准 Markdown 相对路径超链接
       （如 [月轮国](./月轮国.md)、[季沧海](../01_英雄档案/季沧海.md)），兼容 Obsidian、
       Typora、VS Code、GitHub 等所有 Markdown 阅读器。
  3. 自动对场景图做 MD5 去重，并将全部本地图片同步至 naraka_lore_cleaned/assets/。
  4. 输出完整知识库与纯净结构化 JSON（naraka_world_clean.json）。

用法：
  python clean_naraka_lore.py --in ./naraka_lore --out ./naraka_lore_cleaned
"""

import argparse
import hashlib
import json
import posixpath
import re
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

NAV_NOISE_EXACT = {
    "《永劫无间》世界观资料站",
    "我身无拘，吾道无穷！点击了解《永劫无间》世界观",
    "点击右上角按钮",
    "分享到朋友圈",
    "首页",
    "世界地图",
    "世界观",
    "英雄展示",
    "场景展示",
}

PROFILE_KEY_MAP = {
    "年龄": "age",
    "出生地": "birthplace",
    "身份": "identity",
    "喜好食物": "likes_food",
    "讨厌食物": "dislikes_food",
    "爱好": "hobbies",
    "讨厌": "dislikes",
    "CV": "cv",
}


def find_core_world_json(raw_api_dir: Path) -> Tuple[Path, Dict[str, Any]]:
    candidates = sorted(
        raw_api_dir.glob("*.json"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    for path in candidates:
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        data = obj.get("data", obj) if isinstance(obj, dict) else None
        if (
            isinstance(data, dict)
            and "region" in data
            and "sub_region" in data
            and "hero" in data
        ):
            return path, data
    raise FileNotFoundError(
        f"在 {raw_api_dir} 中未找到包含 region/sub_region/hero 字段的世界观 JSON。"
    )


def load_hero_bios(raw_dir: Path) -> Dict[str, Dict[str, Any]]:
    bios_path = raw_dir / "raw_hero_bios.json"
    if bios_path.is_file():
        try:
            data = json.loads(bios_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                print(f"[信息] 已加载英雄传记与本地图索引: {bios_path.name} (共 {len(data)} 条)")
                return data
        except Exception:
            pass
    return {}


def load_deduped_scene_images(raw_dir: Path, dst_assets: Path) -> List[Dict[str, str]]:
    scenes_path = raw_dir / "raw_scene_images.json"
    if not scenes_path.is_file():
        return []
    try:
        raw_list = json.loads(scenes_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw_list, list):
        return []

    seen_md5: Set[str] = set()
    deduped: List[Dict[str, str]] = []
    for item in raw_list:
        fname = item.get("file", "")
        fpath = dst_assets / fname
        if not fname or not fpath.is_file():
            continue
        digest = hashlib.md5(fpath.read_bytes()).hexdigest()
        if digest in seen_md5:
            continue
        seen_md5.add(digest)
        deduped.append(item)

    print(f"[信息] 场景图加载完成: 原始 {len(raw_list)} 张，MD5 去重后 {len(deduped)} 张")
    return deduped


def safe_name(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", text).strip("_") or "未命名"


def make_md_link(
    entity_name: str,
    entity_paths: Dict[str, str],
    current_dir: str,
) -> str:
    """生成跨编辑器通用的标准 Markdown 相对路径超链接。"""
    target_rel = entity_paths.get(entity_name)
    if not target_rel:
        return entity_name
    rel = posixpath.relpath(target_rel, start=current_dir or ".")
    if not rel.startswith("."):
        rel = f"./{rel}"
    return f"[{entity_name}]({rel})"


def add_md_links(
    text: str,
    entity_paths: Dict[str, str],
    current_dir: str,
    self_name: str = "",
) -> str:
    """为正文中的核心实体名称自动添加标准 Markdown 相对路径超链接。"""
    if not text:
        return ""
    sorted_entities = sorted(
        {e for e in entity_paths if e and len(e) >= 2 and e != self_name},
        key=len,
        reverse=True,
    )
    if not sorted_entities:
        return text

    # 匹配尚未被 [...] 包裹的实体词，避免嵌套链接
    pattern = re.compile(
        r"(?<!\[)(" + "|".join(re.escape(e) for e in sorted_entities) + r")(?!\])"
    )
    return pattern.sub(
        lambda m: make_md_link(m.group(1), entity_paths, current_dir), text
    )


def parse_raw_bio_block(raw_bio: str) -> Dict[str, Any]:
    if not raw_bio:
        return {"profile": {}, "voice_lines": [], "story": ""}

    paragraphs = [p.strip() for p in re.split(r"\n+", raw_bio) if p.strip()]
    profile: Dict[str, str] = {}
    voice_lines: List[Tuple[str, str]] = []
    story_paragraphs: List[str] = []

    i = 0
    while i < len(paragraphs):
        line = paragraphs[i]
        if line in NAV_NOISE_EXACT:
            i += 1
            continue

        matched_profile = False
        for cn_key in PROFILE_KEY_MAP:
            m = re.match(rf"^{re.escape(cn_key)}\s*[：:]\s*(.*)$", line)
            if m:
                val = m.group(1).strip()
                if val:
                    profile[cn_key] = val
                matched_profile = True
                break
        if matched_profile:
            i += 1
            continue

        if re.fullmatch(r"\d{2}", line) and i + 1 < len(paragraphs):
            voice_lines.append((line, paragraphs[i + 1]))
            i += 2
            continue

        story_paragraphs.append(line)
        i += 1

    return {
        "profile": profile,
        "voice_lines": voice_lines,
        "story": "\n\n".join(story_paragraphs),
    }


def copy_local_assets(raw_dir: Path, out_dir: Path) -> Path:
    src_assets = raw_dir / "assets"
    dst_assets = out_dir / "assets"
    dst_assets.mkdir(parents=True, exist_ok=True)
    copied = 0
    if src_assets.is_dir():
        for img in src_assets.iterdir():
            if img.is_file():
                shutil.copy2(img, dst_assets / img.name)
                copied += 1
    print(f"[信息] 已同步 {copied} 个本地图片资源至: {dst_assets}")
    return dst_assets


def clean_world_data(raw_dir: Path, out_dir: Path) -> Dict[str, int]:
    raw_api_dir = raw_dir / "raw_api" if (raw_dir / "raw_api").is_dir() else raw_dir
    src_path, data = find_core_world_json(raw_api_dir)
    print(f"[信息] 已定位核心数据源: {src_path.name} (version={data.get('version')})")

    extra_bios = load_hero_bios(raw_dir)

    dir_heroes = out_dir / "01_英雄档案"
    dir_regions = out_dir / "02_势力与地理"
    dir_json = out_dir / "03_结构化数据"
    for d in (out_dir, dir_heroes, dir_regions, dir_json):
        d.mkdir(parents=True, exist_ok=True)

    dst_assets = copy_local_assets(raw_dir, out_dir)
    scene_images = load_deduped_scene_images(raw_dir, dst_assets)

    regions: Dict[str, Dict[str, Any]] = data.get("region", {})
    sub_regions: Dict[str, Dict[str, Any]] = data.get("sub_region", {})
    heroes: Dict[str, Dict[str, Any]] = data.get("hero", {})

    hero_name_by_id: Dict[str, str] = {}
    for hid, h in heroes.items():
        name = (h.get("name") or "").strip()
        hero_name_by_id[hid] = name if name else (h.get("title") or hid)

    region_name_by_id: Dict[str, str] = {
        rid: (r.get("name") or rid).strip() for rid, r in regions.items()
    }

    # 建立实体名称 -> 相对于输出根目录的路径映射（用于生成标准相对超链接）
    entity_paths: Dict[str, str] = {}
    for h in heroes.values():
        h_name = (h.get("name") or "").strip()
        if h_name:
            entity_paths[h_name] = f"01_英雄档案/{safe_name(h_name)}.md"
    for r_name in region_name_by_id.values():
        if r_name:
            entity_paths[r_name] = f"02_势力与地理/{safe_name(r_name)}.md"

    subs_by_region: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    subs_by_hero: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for sub in sub_regions.values():
        rid = sub.get("region_id", "")
        subs_by_region[rid].append(sub)
        r_name = region_name_by_id.get(rid, rid)
        s_name = (sub.get("name") or "").strip()
        for hid in (sub.get("hero_ids") or "").split(","):
            hid = hid.strip()
            if hid and s_name:
                subs_by_hero[hid].append((r_name, s_name))

    # 1. 导出英雄档案
    hero_count = 0
    bio_filled_count = 0
    relation_rows: List[str] = []
    clean_heroes_json: List[Dict[str, Any]] = []

    for hid, h in sorted(heroes.items()):
        name = (h.get("name") or "").strip()
        if not name:
            continue
        hero_count += 1
        title = (h.get("title") or "").strip()
        country = (h.get("country") or "未知").strip()
        url = (h.get("url") or "").strip()

        extra = extra_bios.get(hid) or extra_bios.get(name) or {}
        raw_bio = (extra.get("bio") or h.get("bio") or "").strip()
        parsed = parse_raw_bio_block(raw_bio)
        profile: Dict[str, str] = parsed["profile"]
        voice_lines: List[Tuple[str, str]] = parsed["voice_lines"]
        story: str = parsed["story"]
        if story:
            bio_filled_count += 1

        local_card = extra.get("local_card") or ""
        local_avatar = extra.get("local_avatar") or ""
        local_extras: List[str] = [
            fn for fn in (extra.get("local_extra_images") or []) if (dst_assets / fn).is_file()
        ]
        if local_card and not (dst_assets / local_card).is_file():
            local_card = ""
        if local_avatar and not (dst_assets / local_avatar).is_file():
            local_avatar = ""

        relations = h.get("relations") or []
        rel_lines: List[str] = []
        for rel in relations:
            target_id = rel.get("heroId", "")
            rel_type = (rel.get("name") or "关联").strip()
            target_name = hero_name_by_id.get(target_id, target_id)
            target_link_hero = make_md_link(target_name, entity_paths, "01_英雄档案")
            target_link_root = make_md_link(target_name, entity_paths, ".")
            self_link_root = make_md_link(name, entity_paths, ".")
            rel_lines.append(f"- **{rel_type}**：{target_link_hero}")
            relation_rows.append(f"| {self_link_root} | {rel_type} | {target_link_root} |")

        linked_places = subs_by_hero.get(hid, [])
        place_lines = [
            f"- {make_md_link(r_name, entity_paths, '01_英雄档案')} · {s_name}"
            for r_name, s_name in linked_places
        ]

        fm_lines = [
            "---",
            f"hero_id: {hid}",
            f"name: {name}",
            f'title: "{title}"',
            f'country: "{country}"',
        ]
        for cn_key, en_key in PROFILE_KEY_MAP.items():
            if cn_key in profile:
                safe_val = profile[cn_key].replace('"', '\\"')
                fm_lines.append(f'{en_key}: "{safe_val}"')
        if url:
            fm_lines.append(f'lore_url: "{url}"')
        if local_card:
            fm_lines.append(f'local_card: "{local_card}"')
        if local_avatar:
            fm_lines.append(f'local_avatar: "{local_avatar}"')
        fm_lines.extend(
            [
                "tags:",
                "  - 永劫无间",
                "  - 英雄档案",
                f"  - {safe_name(country)}",
                "---\n",
            ]
        )

        body_parts = [f"# {name}（{title}）\n"]
        if local_card:
            body_parts.append(f"![{name}立绘卡](../assets/{local_card})\n")

        body_parts.append("## 基础档案\n")
        body_parts.append(
            f"- **所属势力/地区**：{make_md_link(country, entity_paths, '01_英雄档案')}"
        )
        for cn_key in PROFILE_KEY_MAP:
            if cn_key in profile:
                val = add_md_links(profile[cn_key], entity_paths, "01_英雄档案", name)
                body_parts.append(f"- **{cn_key}**：{val}")
        if url:
            body_parts.append(f"- **官方传记页**：[查看官网页面]({url})")

        if story:
            body_parts.append(
                f"\n## 人物传记与背景故事\n\n{add_md_links(story, entity_paths, '01_英雄档案', name)}"
            )
        else:
            body_parts.append(
                "\n## 人物传记与背景故事\n\n> 该英雄暂无官方世界观长篇传记（多为联动角色）。"
            )

        if voice_lines:
            body_parts.append("\n## 角色语音与台词\n")
            for num, line_txt in voice_lines:
                body_parts.append(f"- `{num}` {line_txt}")

        body_parts.append(
            "\n## 人物关系网\n\n" + ("\n".join(rel_lines) if rel_lines else "- 暂无记录")
        )
        if place_lines:
            body_parts.append("\n## 关联地点\n\n" + "\n".join(place_lines))

        if local_card or local_avatar or local_extras:
            body_parts.append("\n## 本地视觉素材\n")
            if local_card:
                body_parts.append(f"- **立绘卡**：![{name}立绘卡](../assets/{local_card})")
            if local_avatar:
                body_parts.append(f"- **头像**：![{name}头像](../assets/{local_avatar})")
            for idx, fname in enumerate(local_extras, start=1):
                body_parts.append(f"- **设定图 {idx}**：![{name}设定图{idx}](../assets/{fname})")

        out_file = dir_heroes / f"{safe_name(name)}.md"
        out_file.write_text(
            "\n".join(fm_lines) + "\n" + "\n".join(body_parts) + "\n",
            encoding="utf-8",
        )

        clean_heroes_json.append(
            {
                "hero_id": hid,
                "name": name,
                "title": title,
                "country": country,
                "profile": profile,
                "lore_url": url,
                "local_card": local_card,
                "local_avatar": local_avatar,
                "local_extra_images": local_extras,
                "voice_lines": [{"id": n, "text": t} for n, t in voice_lines],
                "bio": story,
                "relations": [
                    {
                        "relation": rel.get("name"),
                        "target": hero_name_by_id.get(
                            rel.get("heroId", ""), rel.get("heroId", "")
                        ),
                    }
                    for rel in relations
                ],
            }
        )

    # 2. 导出势力与地理
    region_count = 0
    sub_count = 0
    region_summary_rows: List[str] = []
    has_pano_map = (dst_assets / "地图_全景.png").is_file()
    matched_scene_files: Set[str] = set()

    for rid, r in sorted(regions.items()):
        r_name = (r.get("name") or rid).strip()
        region_count += 1
        desc = (r.get("desc") or "").strip()

        r_hero_names = [
            hero_name_by_id[x.strip()]
            for x in (r.get("hero_ids") or "").split(",")
            if x.strip() in hero_name_by_id
            and hero_name_by_id[x.strip()] != "未知英雄"
        ]
        r_heroes_in_region = [
            make_md_link(hn, entity_paths, "02_势力与地理") for hn in r_hero_names
        ]
        r_heroes_in_root = [
            make_md_link(hn, entity_paths, ".") for hn in r_hero_names
        ]

        subs = sorted(subs_by_region.get(rid, []), key=lambda s: s.get("id", 0))
        sub_count += len(subs)
        sub_names = [(s.get("name") or "").strip() for s in subs if (s.get("name") or "").strip()]

        region_summary_rows.append(
            f"| {make_md_link(r_name, entity_paths, '.')} | {len(subs)} | {'、'.join(r_heroes_in_root) if r_heroes_in_root else '暂无'} |"
        )

        region_map_file = ""
        for ext in (".png", ".jpg", ".webp"):
            cand = f"地图_{safe_name(r_name)}{ext}"
            if (dst_assets / cand).is_file():
                region_map_file = cand
                break

        region_scenes: List[Dict[str, str]] = []
        keywords = [r_name] + sub_names
        for sc in scene_images:
            fname = sc.get("file", "")
            title_txt = sc.get("title", "")
            if any(kw and kw in title_txt for kw in keywords):
                region_scenes.append(sc)
                matched_scene_files.add(fname)

        fm = (
            "---\n"
            f"region_id: {rid}\n"
            f"name: {r_name}\n"
            f"sub_region_count: {len(subs)}\n"
            f'map_image: "{region_map_file}"\n'
            "tags:\n"
            "  - 永劫无间\n"
            "  - 势力与地理\n"
            "---\n\n"
        )

        lines = [f"# {r_name}\n"]
        if region_map_file:
            lines.append(f"![{r_name}地图](../assets/{region_map_file})\n")

        if r_heroes_in_region:
            lines.append(f"**关联英雄**：{'、'.join(r_heroes_in_region)}\n")
        lines.append("## 区域起源与背景设定\n")
        lines.append(
            add_md_links(desc, entity_paths, "02_势力与地理", r_name)
            if desc
            else "暂无描述。"
        )

        if region_scenes:
            lines.append("\n## 场景视觉参考\n")
            for sc in region_scenes:
                lines.append(f"- **{sc.get('title', '场景图')}**：![{sc.get('title', '场景图')}](../assets/{sc['file']})")

        if subs:
            lines.append(f"\n## 下属地点与地标（共 {len(subs)} 处）\n")
            for s in subs:
                s_name = (s.get("name") or "").strip()
                s_desc = (s.get("desc") or s.get("hover_desc") or "").strip()
                s_heroes = [
                    make_md_link(hero_name_by_id[x.strip()], entity_paths, "02_势力与地理")
                    for x in (s.get("hero_ids") or "").split(",")
                    if x.strip() in hero_name_by_id
                    and hero_name_by_id[x.strip()] != "未知英雄"
                ]
                lines.append(f"### {s_name}")
                if s_heroes:
                    lines.append(f"- **关联英雄**：{'、'.join(s_heroes)}")
                if s_desc:
                    lines.append(
                        f"\n{add_md_links(s_desc, entity_paths, '02_势力与地理', r_name)}\n"
                    )

        out_file = dir_regions / f"{safe_name(r_name)}.md"
        out_file.write_text(fm + "\n".join(lines) + "\n", encoding="utf-8")

    # 3. 导出总览与关系总表
    unmatched_scenes = [
        sc for sc in scene_images if sc.get("file") not in matched_scene_files
    ]
    overview = [
        "---",
        "title: 永劫无间世界观总览",
        "tags:",
        "  - 永劫无间",
        "  - 剧本总览",
        "---\n",
        "# 《永劫无间》世界观剧本参考总览\n",
        f"数据版本：`version {data.get('version')}` | 收录 **{region_count}** 大势力/地区、**{sub_count}** 个子地点、**{hero_count}** 位实名英雄（其中 **{bio_filled_count}** 位含完整传记与台词，其余 4 位为联动英雄）。\n",
    ]
    if has_pano_map:
        overview.append("## 世界大地图全景\n")
        overview.append("![世界大地图全景](./assets/地图_全景.png)\n")

    overview.extend(
        [
            "## 一、势力与地理索引\n",
            "| 地区/势力 | 子地点数 | 关联英雄 |",
            "| :--- | :---: | :--- |",
            *region_summary_rows,
            "\n## 二、官方人物关系总表\n",
            "| 英雄 | 关系 | 对象 |",
            "| :--- | :---: | :--- |",
            *relation_rows,
            "",
        ]
    )
    if unmatched_scenes:
        overview.append(f"## 三、官网场景视觉参考（共 {len(unmatched_scenes)} 张）\n")
        for sc in unmatched_scenes:
            overview.append(f"- **{sc.get('title', '场景图')}**：![{sc.get('title', '场景图')}](./assets/{sc['file']})")
        overview.append("")

    (out_dir / "00_总览与人物关系网.md").write_text(
        "\n".join(overview), encoding="utf-8"
    )

    # 4. 导出纯净结构化 JSON
    clean_json = {
        "version": data.get("version"),
        "panorama_map": "地图_全景.png" if has_pano_map else "",
        "regions": [
            {
                "region_id": r.get("region_id"),
                "name": r.get("name"),
                "desc": r.get("desc"),
                "heroes": [
                    hero_name_by_id[x.strip()]
                    for x in (r.get("hero_ids") or "").split(",")
                    if x.strip() in hero_name_by_id
                ],
                "sub_regions": [
                    {
                        "name": s.get("name"),
                        "desc": s.get("desc") or s.get("hover_desc"),
                        "heroes": [
                            hero_name_by_id[x.strip()]
                            for x in (s.get("hero_ids") or "").split(",")
                            if x.strip() in hero_name_by_id
                        ],
                    }
                    for s in sorted(
                        subs_by_region.get(rid, []), key=lambda x: x.get("id", 0)
                    )
                ],
            }
            for rid, r in sorted(regions.items())
        ],
        "heroes": clean_heroes_json,
        "scenes": scene_images,
    }
    (dir_json / "naraka_world_clean.json").write_text(
        json.dumps(clean_json, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return {
        "regions": region_count,
        "sub_regions": sub_count,
        "heroes": hero_count,
        "bios": bio_filled_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="清洗《永劫无间》爬虫数据（标准相对链接版）")
    parser.add_argument("--in", dest="in_dir", default="./naraka_lore", help="原始爬虫目录")
    parser.add_argument(
        "--out", dest="out_dir", default="./naraka_lore_cleaned", help="清洗后输出目录"
    )
    args = parser.parse_args()

    stats = clean_world_data(Path(args.in_dir).resolve(), Path(args.out_dir).resolve())
    print(
        f"[完成] 共清洗 {stats['regions']} 个地区、{stats['sub_regions']} 个子地点、{stats['heroes']} 位英雄（含完整传记: {stats['bios']}）。"
    )


if __name__ == "__main__":
    main()