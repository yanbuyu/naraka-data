#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《永劫无间》官方世界观资料站全量抓取脚本（世界观 + 大地图截图 + 场景图 + 英雄传记 + 本地图片）

功能：
  1. 抓取世界观资料站 (world) 与世界大地图 (worldmap)，拦截保存核心 JSON 接口到 raw_api/。
  2. 对世界大地图截取全景图 (assets/地图_全景.png)，并尝试定位/点击各区域截取区域视图。
  3. 自动访问官网“场景展示”栏目，抓取场景说明与高清场景图到本地 assets/（索引存入 raw_scene_images.json）。
  4. 自动从核心 JSON 解析全部实名英雄的官方传记页 (lore_url)，下载立绘卡/头像/设定图到本地 assets/，
     并抓取长篇传记与台词存入 raw_hero_bios.json。

抓完后，只需运行一次 `python clean_naraka_lore.py` 即可生成离线可用的剧本知识库。

安装依赖：
  pip install playwright beautifulsoup4 requests
  python -m playwright install chromium

运行示例：
  python crawl_naraka_world.py --out ./naraka_lore
  python crawl_naraka_world.py --out ./naraka_lore --headed
"""

import argparse
import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import Page, Response, sync_playwright

TARGETS = {
    "world": "https://www.yjwujian.cn/world/",
    "worldmap": "https://www.yjwujian.cn/worldmap/",
}

IGNORED_API_KEYWORDS = (
    "analytics",
    "beacon",
    "collect",
    "log.",
    "sentry",
    "track",
    "hm.baidu.com",
    "googletagmanager",
)

NOISE_KEYWORDS = (
    "藏宝阁",
    "云・永劫",
    "赛事中心",
    "世界冠军赛",
    "NBPL职业联赛",
    "健康游戏忠告",
    "杭州残锋网络科技有限公司",
    "网易游戏隐私政策",
    "防沉迷",
    "推荐使用竖屏浏览",
    "点击右上角按钮分享",
    "游戏下载",
    "新闻公告",
    "举报入口",
    "前往手游",
    "个人中心",
    "登录",
    "退出",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.yjwujian.cn/",
}


def safe_filename(text: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", text).strip("_")
    return (cleaned or "untitled")[:max_len]


def ensure_dirs(base_dir: Path) -> Dict[str, Path]:
    dirs = {
        "root": base_dir,
        "raw_api": base_dir / "raw_api",
        "raw_hero_api": base_dir / "raw_hero_api",
        "raw_html": base_dir / "raw_html",
        "assets": base_dir / "assets",
        "markdown": base_dir / "markdown",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


class ApiRecorder:
    """监听并保存页面加载过程中触发的 JSON 接口响应。"""

    def __init__(self, save_dir: Path, prefix: str) -> None:
        self.save_dir = save_dir
        self.prefix = prefix
        self.seen_hashes: Set[str] = set()
        self.count = 0

    def handle_response(self, response: Response) -> None:
        url = response.url
        if any(kw in url.lower() for kw in IGNORED_API_KEYWORDS):
            return

        content_type = response.headers.get("content-type", "").lower()
        is_json_like = (
            "application/json" in content_type
            or "text/json" in content_type
            or url.split("?")[0].endswith(".json")
        )
        if not is_json_like or response.status != 200:
            return

        try:
            body_bytes = response.body()
            if not body_bytes or len(body_bytes) < 20:
                return
            data = json.loads(body_bytes.decode("utf-8", errors="replace"))
        except Exception:
            return

        digest = hashlib.md5(body_bytes).hexdigest()
        if digest in self.seen_hashes:
            return
        self.seen_hashes.add(digest)

        self.count += 1
        parsed = urlparse(url)
        tail = safe_filename(Path(parsed.path).name or "api_data", 40)
        filename = f"{self.prefix}_{self.count:03d}_{tail}_{digest[:6]}.json"
        out_path = self.save_dir / filename

        payload = {
            "source_url": url,
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "data": data,
        }
        out_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  [API] 已捕获 JSON: {filename}")


def download_image_to(
    url: str,
    assets_dir: Path,
    stem_name: Optional[str] = None,
    downloaded_map: Optional[Dict[str, str]] = None,
) -> str:
    if not url or url.startswith("data:"):
        return ""
    if downloaded_map is not None and url in downloaded_map:
        return downloaded_map[url]

    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200 or not resp.content:
            return ""
        ext = Path(urlparse(url).path).suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}:
            ext = ".png"
        if stem_name:
            filename = f"{safe_filename(stem_name)}{ext}"
        else:
            digest = hashlib.md5(url.encode("utf-8")).hexdigest()[:10]
            filename = f"{digest}{ext}"

        target = assets_dir / filename
        target.write_bytes(resp.content)
        if downloaded_map is not None:
            downloaded_map[url] = filename
        return filename
    except Exception:
        return ""


def scroll_and_interact(page: Page, delay: float) -> List[Dict[str, str]]:
    snapshots: List[Dict[str, str]] = []
    seen_texts: Set[str] = set()

    def capture_snapshot(label: str) -> None:
        html = page.content()
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = "\n".join(
            line.strip()
            for line in soup.get_text("\n").splitlines()
            if line.strip()
        )
        sig = hashlib.md5(text.encode("utf-8")).hexdigest()
        if sig not in seen_texts and len(text) > 30:
            seen_texts.add(sig)
            snapshots.append({"label": label, "html": html, "text": text})

    for step in range(4):
        page.evaluate(
            f"window.scrollTo(0, document.body.scrollHeight * {(step + 1) / 4})"
        )
        time.sleep(delay * 0.5)
    capture_snapshot("initial_view")

    candidate_selectors = [
        "[class*='tab'] li",
        "[class*='nav'] li",
        "[class*='menu'] li",
        "[class*='item']",
        "[class*='card']",
        "[class*='hero']",
        "[class*='area']",
        "[class*='city']",
    ]
    clicked_count = 0
    max_clicks = 30

    for selector in candidate_selectors:
        if clicked_count >= max_clicks:
            break
        try:
            elements = page.locator(selector)
            total = min(elements.count(), 15)
            for idx in range(total):
                if clicked_count >= max_clicks:
                    break
                el = elements.nth(idx)
                try:
                    if not el.is_visible(timeout=400):
                        continue
                    label_text = (el.inner_text(timeout=400) or "").strip()
                    if not label_text or len(label_text) > 30:
                        continue
                    el.click(timeout=1200)
                    clicked_count += 1
                    time.sleep(delay)
                    capture_snapshot(f"click_{safe_filename(label_text, 30)}")
                except Exception:
                    continue
        except Exception:
            continue

    return snapshots


def save_raw_snapshots(
    name: str,
    base_url: str,
    snapshots: List[Dict[str, str]],
    dirs: Dict[str, Path],
) -> None:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for i, snap in enumerate(snapshots, start=1):
        label = snap["label"]
        md_path = dirs["markdown"] / f"{name}_{i:02d}_{label}.md"
        md_path.write_text(
            f"---\ntitle: {name}_{label}\nsource_site: {base_url}\ncrawled_at: \"{now_str}\"\n---\n\n{snap['text']}\n",
            encoding="utf-8",
        )
        html_path = dirs["raw_html"] / f"{name}_{i:02d}_{label}.html"
        html_path.write_text(snap["html"], encoding="utf-8")


def crawl_base_sites(dirs: Dict[str, Path], headless: bool, delay: float) -> None:
    """第一阶段：抓取 world 与 worldmap，获取核心结构化 JSON。"""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        for name, url in TARGETS.items():
            print(f"\n=== [阶段1] 抓取 [{name}]: {url} ===")
            recorder = ApiRecorder(dirs["raw_api"], prefix=name)
            page = context.new_page()
            page.on("response", recorder.handle_response)
            try:
                page.goto(url, wait_until="networkidle", timeout=45000)
            except Exception as exc:
                print(f"  [警告] 等待 networkidle 超时，继续处理当前 DOM: {exc}")

            time.sleep(delay)
            if name == "worldmap":
                # 点击屏幕中央跳过“点击屏幕开始探索”封面，再截取大地图全景
                page.mouse.click(720, 450)
                time.sleep(delay + 1.5)
                pano_path = dirs["assets"] / "地图_全景.png"
                page.screenshot(path=str(pano_path))
                print(f"  [地图] 已保存全景截图: {pano_path.name}")

            snapshots = scroll_and_interact(page, delay=delay)
            save_raw_snapshots(name, url, snapshots, dirs)
            page.close()
            print(f"=== [{name}] 完成，捕获 {recorder.count} 个 JSON 接口 ===")

        browser.close()


def find_core_world_data(raw_api_dir: Path) -> Optional[Dict[str, Any]]:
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
        if isinstance(data, dict) and "hero" in data and "region" in data:
            return data
    return None


def extract_story_from_html(html: str) -> Tuple[str, List[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()

    clean_lines: List[str] = []
    seen: Set[str] = set()
    for line in soup.get_text("\n").splitlines():
        line = line.strip()
        if not line or len(line) <= 1 or line in seen:
            continue
        if any(kw in line for kw in NOISE_KEYWORDS):
            continue
        seen.add(line)
        clean_lines.append(line)

    images: List[str] = []
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        if any(skip in src.lower() for skip in ("qr", "logo", "icon", "weixin", "share")):
            continue
        if src not in images:
            images.append(src)

    return "\n\n".join(clean_lines), images


def crawl_map_and_scenes(dirs: Dict[str, Path], headless: bool, delay: float) -> None:
    """第二阶段：截取各地区大地图视图 + 抓取官网“场景展示”高清场景图。"""
    data = find_core_world_data(dirs["raw_api"])
    region_names = [
        (r.get("name") or "").strip()
        for r in (data.get("region", {}) if data else {}).values()
        if (r.get("name") or "").strip()
    ]

    scene_records: List[Dict[str, str]] = []
    downloaded_map: Dict[str, str] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        page = context.new_page()

        # A. 大地图全景及各区域尝试聚焦截图
        print("\n=== [阶段2A] 抓取大地图全景与区域视图 ===")
        try:
            page.goto(TARGETS["worldmap"], wait_until="networkidle", timeout=45000)
            time.sleep(delay + 1.0)
            # 点击屏幕中央跳过“无间域 - 点击屏幕开始探索”封面
            page.mouse.click(720, 450)
            time.sleep(delay + 1.5)
            pano_path = dirs["assets"] / "地图_全景.png"
            page.screenshot(path=str(pano_path))
            print(f"  [地图] 已更新全景图: {pano_path.name}")

            for r_name in region_names:
                try:
                    loc = page.get_by_text(r_name, exact=True)
                    if loc.count() > 0 and loc.first.is_visible(timeout=500):
                        loc.first.click(timeout=1500)
                        time.sleep(delay)
                        shot_name = f"地图_{safe_filename(r_name)}.png"
                        page.screenshot(path=str(dirs["assets"] / shot_name))
                        print(f"  [地图] 已截取区域视图: {shot_name}")
                except Exception:
                    continue
        except Exception as exc:
            print(f"  [警告] 大地图截图过程异常: {exc}")

        # B. 访问世界观站“场景展示”抓取高清场景图
        print("\n=== [阶段2B] 抓取世界观站“场景展示”高清图 ===")
        try:
            page.goto(TARGETS["world"], wait_until="networkidle", timeout=45000)
            time.sleep(delay)
            scene_nav = page.get_by_text("场景展示", exact=False)
            if scene_nav.count() > 0:
                scene_nav.first.click(timeout=3000)
                time.sleep(delay + 1.0)

                # 尝试遍历场景展示列表/轮播
                seen_imgs: Set[str] = set()
                for step in range(15):
                    soup = BeautifulSoup(page.content(), "html.parser")
                    page_text = " ".join(
                        l.strip()
                        for l in soup.get_text("\n").splitlines()
                        if l.strip() and not any(kw in l for kw in NOISE_KEYWORDS)
                    )
                    for img in soup.find_all("img"):
                        src = (img.get("src") or img.get("data-src") or "").strip()
                        if not src or src.startswith("data:") or src in seen_imgs:
                            continue
                        if any(skip in src.lower() for skip in ("qr", "logo", "icon", "weixin", "share")):
                            continue
                        seen_imgs.add(src)
                        idx = len(scene_records) + 1
                        alt = (img.get("alt") or f"场景_{idx:02d}").strip()
                        fname = download_image_to(
                            src,
                            dirs["assets"],
                            stem_name=f"场景_{idx:02d}_{alt}",
                            downloaded_map=downloaded_map,
                        )
                        if fname:
                            scene_records.append(
                                {
                                    "file": fname,
                                    "title": alt,
                                    "context": page_text[:300],
                                    "source_url": src,
                                }
                            )
                            print(f"  [场景] 已下载: {fname}")

                    # 尝试点击下一个场景缩略图或下一页按钮
                    clicked_next = False
                    for sel in ("[class*='next']", "[class*='right']", "[class*='swiper-button-next']"):
                        try:
                            btn = page.locator(sel)
                            if btn.count() > 0 and btn.first.is_visible(timeout=400):
                                btn.first.click(timeout=1000)
                                time.sleep(delay)
                                clicked_next = True
                                break
                        except Exception:
                            continue
                    if not clicked_next:
                        break
        except Exception as exc:
            print(f"  [警告] 场景展示抓取异常: {exc}")

        browser.close()

    out_scenes = dirs["root"] / "raw_scene_images.json"
    out_scenes.write_text(
        json.dumps(scene_records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"=== 地图与场景抓取完成，共记录 {len(scene_records)} 张场景图 ===")


def crawl_heroes_and_assets(dirs: Dict[str, Path], headless: bool, delay: float) -> None:
    """第三阶段：读取核心 JSON 中的全部英雄，下载立绘/头像到本地并抓取长篇传记。"""
    data = find_core_world_data(dirs["raw_api"])
    if not data:
        print("\n[警告] 未在 raw_api/ 中找到包含 hero 字段的核心 JSON，跳过英雄传记抓取。")
        return

    heroes: Dict[str, Dict[str, Any]] = data.get("hero", {})
    targets = [
        (hid, h)
        for hid, h in sorted(heroes.items())
        if (h.get("name") or "").strip()
    ]
    print(f"\n=== [阶段3] 开始下载 {len(targets)} 位英雄的本地图片并抓取传记 ===")

    downloaded_map: Dict[str, str] = {}
    hero_bios: Dict[str, Dict[str, Any]] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        page = context.new_page()
        captured_api: List[Dict[str, Any]] = []

        def on_response(resp: Response) -> None:
            ctype = resp.headers.get("content-type", "").lower()
            if resp.status == 200 and (
                "application/json" in ctype or resp.url.split("?")[0].endswith(".json")
            ):
                try:
                    captured_api.append({"url": resp.url, "data": resp.json()})
                except Exception:
                    pass

        page.on("response", on_response)

        for idx, (hid, h) in enumerate(targets, start=1):
            name = (h.get("name") or "").strip()
            lore_url = (h.get("url") or "").strip()
            card_url = (h.get("card") or "").strip()
            avatar_url = (h.get("avatar") or "").strip()

            local_card = download_image_to(
                card_url, dirs["assets"], stem_name=f"{name}_立绘卡", downloaded_map=downloaded_map
            )
            local_avatar = download_image_to(
                avatar_url, dirs["assets"], stem_name=f"{name}_头像", downloaded_map=downloaded_map
            )

            bio_text = ""
            local_extra_imgs: List[str] = []
            if lore_url:
                captured_api.clear()
                print(f"[{idx}/{len(targets)}] 抓取 {name} ({hid}): {lore_url}")
                try:
                    page.goto(lore_url, wait_until="networkidle", timeout=35000)
                except Exception as exc:
                    print(f"  [警告] 超时，继续提取当前页面: {exc}")

                time.sleep(delay)
                for tab_text in ("背景故事", "英雄传记", "人物传记", "故事", "传记"):
                    try:
                        loc = page.get_by_text(tab_text, exact=False)
                        if loc.count() > 0 and loc.first.is_visible(timeout=400):
                            loc.first.click(timeout=1000)
                            time.sleep(0.8)
                    except Exception:
                        continue

                bio_text, extra_urls = extract_story_from_html(page.content())
                for img_i, img_u in enumerate(extra_urls, start=1):
                    if img_u in {card_url, avatar_url}:
                        continue
                    fname = download_image_to(
                        img_u,
                        dirs["assets"],
                        stem_name=f"{name}_设定图_{img_i:02d}",
                        downloaded_map=downloaded_map,
                    )
                    if fname and fname not in local_extra_imgs:
                        local_extra_imgs.append(fname)

                if captured_api:
                    (dirs["raw_hero_api"] / f"{hid}_{safe_filename(name)}.json").write_text(
                        json.dumps(captured_api, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                print(
                    f"  -> 正文 {len(bio_text)} 字 | 本地图片: 立绘={bool(local_card)}, 头像={bool(local_avatar)}, 补充图={len(local_extra_imgs)}"
                )
            else:
                print(f"[{idx}/{len(targets)}] {name} ({hid}) 无传记页链接，已仅下载图片。")

            hero_bios[hid] = {
                "hero_id": hid,
                "hero_name": name,
                "bio": bio_text,
                "local_card": local_card,
                "local_avatar": local_avatar,
                "local_extra_images": local_extra_imgs,
            }

        browser.close()

    out_bios = dirs["root"] / "raw_hero_bios.json"
    out_bios.write_text(
        json.dumps(hero_bios, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n[完成] 英雄传记与本地图片索引已保存至: {out_bios}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="《永劫无间》官方世界观全量抓取脚本（世界观+大地图截图+场景图+英雄传记+本地图片）"
    )
    parser.add_argument("--out", default="./naraka_lore", help="原始数据输出目录")
    parser.add_argument("--headed", action="store_true", help="开启有头模式方便调试")
    parser.add_argument("--delay", type=float, default=1.5, help="每次交互等待秒数")
    parser.add_argument(
        "--skip-base",
        action="store_true",
        help="跳过第1阶段（若已抓过 world/worldmap，只补抓地图截图、场景图与英雄传记）",
    )
    args = parser.parse_args()

    dirs = ensure_dirs(Path(args.out).resolve())
    if not args.skip_base:
        crawl_base_sites(dirs, headless=not args.headed, delay=args.delay)
    crawl_map_and_scenes(dirs, headless=not args.headed, delay=args.delay)
    crawl_heroes_and_assets(dirs, headless=not args.headed, delay=args.delay)

    print("\n全部抓取完成！下一步请运行清洗脚本：")
    print(f"  python clean_naraka_lore.py --in {args.out} --out ./naraka_lore_cleaned")


if __name__ == "__main__":
    main()