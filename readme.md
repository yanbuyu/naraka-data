# 《永劫无间》世界观资料爬虫与剧本参考库

用于抓取《永劫无间》官方世界观资料站与世界大地图数据，并一键清洗为离线可用的 Obsidian / Notion 剧本参考知识库。

## 环境准备

需要 Python 3.9+ 环境，安装依赖及 Chromium 浏览器内核：

```powershell
pip install playwright beautifulsoup4 requests
python -m playwright install chromium
```

## 快速操作

整个流程拆分为**抓取**与**清洗**两个独立脚本：

### 1. 全量抓取官方资料

```powershell
python crawl_naraka_world.py --out ./naraka_lore
```

- 自动抓取世界观资料站、世界大地图接口，自动跳过进入封面截取**世界大地图全景**，并抓取「场景展示」高清场景图与全部英雄的长篇传记、台词及立绘/头像/设定图。
- 常用参数：
  - `--headed`：开启有头浏览器模式，方便观察抓取过程。
  - `--skip-base`：跳过第 1 阶段基础接口抓取，仅补抓大地图截图、场景图、英雄传记与本地图片。
  - `--delay 1.5`：调整每次页面交互后的等待秒数（默认 `1.5`）。

### 2. 一次性清洗生成剧本参考库

```powershell
python clean_naraka_lore.py --in ./naraka_lore --out ./naraka_lore_cleaned
```

- 自动过滤网页导航噪音与 Cocos 引擎冗余文件，并对场景图做 **MD5 去重**。
- 自动拆解英雄基础属性（年龄、出生地、身份、喜好/讨厌食物、爱好、CV）、编号语音台词与长篇传记，并添加 Obsidian `[[双链]]`。
- 自动将本地图片（立绘、头像、设定图、大地图全景、场景图）同步至输出目录，Markdown 内全部使用离线相对路径（`../assets/...`）。

## 项目结构

```text
.
├── crawl_naraka_world.py        # 抓取脚本（世界观 + 大地图全景 + 场景图 + 英雄传记 + 本地图片）
├── clean_naraka_lore.py         # 清洗脚本（MD5去重 + 离线 Markdown 知识库 + 结构化 JSON）
├── README.md                    # 项目说明文档
│
├── naraka_lore/                 # [原始数据] 爬虫输出目录
│   ├── raw_api/                 # 捕获的官网原始 JSON 接口
│   ├── raw_hero_api/            # 英雄详情页捕获的接口备份
│   ├── raw_hero_bios.json       # 英雄长篇传记与本地图片索引
│   ├── raw_scene_images.json    # 官网「场景展示」图片索引
│   ├── raw_html/                # 页面 HTML 快照备份
│   └── assets/                  # 下载到本地的立绘、头像、设定图、大地图全景与场景图
│
└── naraka_lore_cleaned/         # [成品知识库] 可直接导入 Obsidian / Notion
    ├── 00_总览与人物关系网.md    # 大地图全景、势力索引、关系总表与去重场景图集
    ├── 01_英雄档案/              # 29 位英雄档案（含基础属性、传记、台词、本地图）
    ├── 02_势力与地理/            # 8 大势力起源设定及 207 个下属地标详情
    ├── 03_结构化数据/
    │   └── naraka_world_clean.json  # 纯净结构化 JSON，适合导入数据库或喂给 AI
    └── assets/                  # 同步后的离线图片资源目录（共 146 个文件）
```

## 说明与限制

- 联动英雄（如妖刀姬、殷紫萍、张起灵、李寻欢）在官网世界观站暂无独立传记页，档案中仅保留关系网与立绘素材。

## 开源协议与版权声明

- **开源协议适用范围**：本项目根目录下的 `LICENSE`（GNU General Public License v3.0）**仅适用于项目源码（`crawl_naraka_world.py`、`clean_naraka_lore.py`）及文档（`README.md`）**，不包含 `naraka_lore/` 与 `naraka_lore_cleaned/` 目录下的任何游戏文本、设定资料与图片素材。
- **原素材版权归属**：《永劫无间》相关的所有世界观设定、角色传记、语音台词、立绘、头像、场景图及大地图画面，其知识产权均归 **网易游戏 / 二十四工作室（24 Entertainment）** 所有。
- **使用限制与下架声明**：仓库内整理的世界观资料仅限个人学习、设定考据与内部剧本参考使用，**严禁用于任何商业用途、二次分发或付费售卖**。如官方或版权方认为相关内容存在侵权，请通过 Issue 联系，本仓库将第一时间删除相关数据目录。