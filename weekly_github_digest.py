#!/usr/bin/env python3
"""每周 GitHub 热门项目摘要 - 抓取 Trending 并用中文介绍每个项目的用途和价值。"""

import smtplib
import json
import os
import re
import sys
import time
import urllib.request
import urllib.parse
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# 修复 Windows 控制台 UTF-8 输出问题
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ============ 配置区 ============
CONFIG = {
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "sender": "1851953715@qq.com",
    "password": "",
    "receiver": "1851953715@qq.com",
}
# ===============================


def translate_to_chinese(text):
    """使用 MyMemory 免费翻译 API 将英文翻译为中文。"""
    if not text or not text.strip():
        return ""
    chinese_chars = sum(1 for c in text if '一' <= c <= '鿿')
    if chinese_chars > len(text) * 0.3:
        return text

    url = "https://api.mymemory.translated.net/get"
    params = urllib.parse.urlencode({
        "q": text[:500],
        "langpair": "en|zh-CN",
    })
    req = urllib.request.Request(
        f"{url}?{params}",
        headers={"User-Agent": "WeeklyDigest/1.0"}
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        translated = data.get("responseData", {}).get("translatedText", "")
        if translated and translated != text:
            return translated
        return text
    except Exception as e:
        print(f"  [WARN] 翻译失败: {e}")
        return text


def fetch_repo_details(full_name):
    """通过 GitHub API 获取仓库的详细信息和 topics。"""
    url = f"https://api.github.com/repos/{full_name}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "WeeklyDigest/1.0",
            "Accept": "application/vnd.github.mercy-preview+json",
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        return {
            "description": (data.get("description") or ""),
            "language": data.get("language") or "",
            "topics": data.get("topics", []),
            "stars_total": data.get("stargazers_count", 0),
        }
    except Exception:
        return {"description": "", "language": "", "topics": [], "stars_total": 0}


def fetch_github_trending():
    """抓取 GitHub Trending 页面。"""
    all_repos = []
    for since in ("weekly", "daily"):
        url = f"https://github.com/trending?since={since}"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml",
        })

        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                html = resp.read().decode()
        except Exception as e:
            print(f"[WARN] Trending 页面请求失败 ({since}): {e}")
            continue

        articles = re.findall(r'<article class="Box-row">(.*?)</article>', html, re.DOTALL)

        for block in articles:
            links = re.findall(r'href="/([^/"]+/[^/"]+)"', block)
            repo_link = None
            for link in links:
                if link.count("/") == 1 and not link.startswith(
                    ("login", "settings", "sponsors", "topics", "trending", "explore",
                     "notifications", "account", "contact", "site", "security", "pricing")):
                    parts = link.split("/")
                    if len(parts) == 2 and parts[0] and parts[1] and not parts[1].startswith("?"):
                        repo_link = link
                        break

            if not repo_link:
                continue

            desc_match = re.search(
                r'<p[^>]*class="[^"]*col-9[^"]*"[^>]*>\s*(.*?)\s*</p>', block, re.DOTALL)
            desc = desc_match.group(1).strip() if desc_match else ""
            desc = re.sub(r'<[^>]+>', '', desc)

            lang_match = re.search(
                r'<span itemprop="programmingLanguage">\s*(.*?)\s*</span>', block)
            lang = lang_match.group(1).strip() if lang_match else ""

            star_match = re.search(
                r'(\d[\d,]*)\s*stars?\s*this\s*(week|month|today|year)', block, re.IGNORECASE)
            if star_match:
                stars = int(star_match.group(1).replace(",", ""))
            else:
                stars = 0

            if not any(r["full_name"] == repo_link for r in all_repos):
                all_repos.append({
                    "full_name": repo_link,
                    "description": desc,
                    "language": lang,
                    "stargazers_count": stars,
                    "html_url": f"https://github.com/{repo_link}",
                    "topics": [],
                })

        if len(all_repos) >= 20:
            break

    all_repos.sort(key=lambda r: r["stargazers_count"], reverse=True)
    return all_repos[:20]


def enrich_repos(repos):
    """通过 API 获取 topics 和更准确的描述，然后串行翻译。"""
    def enrich_one(repo):
        name = repo["full_name"]
        print(f"  [INFO] 获取 {name} ...")
        details = fetch_repo_details(name)
        # 用 API 返回的 description 覆盖（通常更准确）
        if details["description"]:
            repo["description"] = details["description"]
        if details["language"]:
            repo["language"] = details["language"]
        repo["topics"] = details["topics"]
        repo["stars_total"] = details["stars_total"]
        return repo

    enriched = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(enrich_one, r): r for r in repos}
        for f in as_completed(futures):
            enriched.append(f.result())
    enriched.sort(key=lambda r: r["stargazers_count"], reverse=True)

    # 串行翻译，MyMemory API 免费额度充足无需长延迟
    print("[INFO] 正在翻译项目描述...")
    for i, repo in enumerate(enriched):
        desc = repo.get("description") or ""
        print(f"  翻译 {i+1}/{len(enriched)}: {repo['full_name']}")
        repo["desc_cn"] = translate_to_chinese(desc)
        time.sleep(0.3)  # 礼貌性延迟

    return enriched


def generate_usefulness(repo):
    """根据仓库的 topics、语言和描述生成中文价值点评。"""
    name = repo["full_name"].lower()
    desc = (repo.get("description") or "").lower()
    topics = [t.lower() for t in repo.get("topics", [])]
    lang = (repo.get("language") or "").lower()
    stars = repo.get("stargazers_count", 0)

    category_map = [
        (["ai", "llm", "gpt", "chatgpt", "openai", "claude", "deepseek", "agent",
          "rag", "machine-learning", "deep-learning", "nlp", "transformer", "neural"],
         "AI/大模型赛道，可以用来学习最新 Agent/RAG 实践，或直接集成到自己的项目里。"),
        (["mcp", "model-context-protocol"],
         "MCP 协议相关，能让 AI 助手直接操控本地工具和文件，扩展性强。"),
        (["rust"], "Rust 项目，性能和内存安全是亮点，适合系统级开发参考。"),
        (["go", "golang"], "Go 语言项目，云原生和后端基础设施的热门选择。"),
        (["typescript", "javascript", "react", "vue", "nextjs", "next.js", "nuxt",
          "svelte", "frontend", "ui", "css", "tailwind"],
         "前端/全栈项目，可以学到最新的 UI 框架和开发范式。"),
        (["python", "django", "flask", "fastapi", "pytorch", "tensorflow"],
         "Python 生态项目，上手快，适合快速验证想法或做数据分析。"),
        (["cli", "terminal", "tui", "command-line", "devtools", "tool"],
         "开发者工具/CLI 类，直接提升日常工作效率。"),
        (["database", "sql", "postgres", "sqlite", "mysql", "redis", "vector"],
         "数据库/存储方向，关注其数据模型和查询性能设计。"),
        (["security", "hacking", "cve", "exploit", "vulnerability", "pentest"],
         "安全领域，了解攻防手法对写出更健壮的代码有帮助。"),
        (["game", "engine", "graphics", "render", "3d", "webgl", "vulkan", "opengl"],
         "游戏/图形学项目，技术深度高，也适合学习渲染管线。"),
        (["compiler", "interpreter", "parser", "programming-language", "wasm"],
         "编译器/语言设计方向，适合想深入理解计算机底层原理的同学。"),
        (["ios", "swift", "android", "kotlin", "flutter", "mobile", "react-native"],
         "移动端项目，可以了解最新的跨平台开发方案。"),
        (["docker", "kubernetes", "devops", "ci", "cd", "infrastructure", "cloud"],
         "DevOps/云原生基础设施，对搭建和运维自己的服务有参考价值。"),
        (["api", "rest", "graphql", "grpc", "microservice", "serverless"],
         "API/后端架构方向，适合学习服务设计和接口规范。"),
        (["data", "visualization", "analytics", "dashboard", "monitoring"],
         "数据可视化/监控类，对做数据展示和运维看板有参考价值。"),
        (["blockchain", "crypto", "web3", "solidity", "smart-contract"],
         "Web3/区块链方向，关注其去中心化架构和经济模型设计。"),
    ]

    for keywords, comment in category_map:
        if any(k in name or k in desc or k in topics or k == lang for k in keywords):
            return comment

    if stars > 5000:
        return "本周爆款项目，社区关注度极高，值得点进去了解它在解决什么问题。"
    elif stars > 1000:
        return "热度较高，说明解决了一个真实存在的痛点，建议快速浏览 README。"

    return "新鲜项目，趁现在关注可以跟上最新的技术趋势。"


def generate_html(repos):
    """生成中文 HTML 邮件内容。"""
    now = datetime.now().strftime("%Y年%m月%d日")
    items_html = ""

    for i, repo in enumerate(repos, 1):
        name = repo.get("full_name", "unknown")
        desc_cn = repo.get("desc_cn") or repo.get("description") or "暂无描述"
        desc_en = repo.get("description") or ""
        stars = repo.get("stargazers_count", 0)
        stars_total = repo.get("stars_total", 0)
        language = repo.get("language") or ""
        url = repo.get("html_url", "#")
        topics = repo.get("topics", [])
        usefulness = generate_usefulness(repo)

        stars_display = f"⭐ {stars:,} / 周"
        if stars_total:
            stars_display += f" &middot; 共 {stars_total:,}"

        desc_html = ""
        if desc_cn != desc_en and desc_en:
            desc_html = f"""
                <div style="font-size:13px;color:#586069;margin-top:4px;">
                    原文：{desc_en}
                </div>"""

        items_html += f"""
        <tr>
            <td style="padding:18px 16px;border-bottom:1px solid #e1e4e8;">
                <div style="font-size:17px;font-weight:bold;">
                    <a href="{url}" style="color:#0366d6;text-decoration:none;" target="_blank">
                        {i}. {name}
                    </a>
                    <span style="font-size:13px;color:#586069;margin-left:8px;">{stars_display}</span>
                </div>
                <div style="margin-top:6px;">
                    {f'<span style="font-size:12px;background:#f1f8ff;padding:2px 7px;border-radius:3px;margin-right:6px;">{language}</span>' if language else ''}
                    {" ".join(f'<span style="font-size:12px;background:#f0f0f0;padding:2px 7px;border-radius:3px;margin-right:4px;">{t}</span>' for t in topics[:6])}
                </div>
                <div style="font-size:15px;color:#24292e;margin-top:8px;line-height:1.7;">
                    <strong>做什么：</strong>{desc_cn}
                </div>{desc_html}
                <div style="font-size:14px;color:#0366d6;margin-top:6px;line-height:1.6;">
                    <strong>为什么值得关注：</strong>{usefulness}
                </div>
            </td>
        </tr>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8"></head>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;
             max-width:720px;margin:0 auto;padding:20px;background:#f6f8fa;">
    <div style="background:#fff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,.12);padding:24px;">
        <h1 style="font-size:22px;color:#24292e;border-bottom:2px solid #0366d6;padding-bottom:12px;">
            GitHub 本周热门项目速递
        </h1>
        <p style="color:#586069;font-size:14px;">{now} / 自动整理 / 共 {len(repos)} 个项目</p>
        <table style="width:100%;border-collapse:collapse;margin-top:16px;">
            {items_html}
        </table>
        <div style="margin-top:24px;padding:16px;background:#f1f8ff;border-radius:6px;font-size:13px;color:#586069;">
            <p style="margin:0;">本邮件由自动化脚本每周一自动生成并发送。</p>
            <p style="margin:4px 0 0 0;">数据来源：<a href="https://github.com/trending" style="color:#0366d6;">GitHub Trending</a> / 翻译：Google Translate</p>
            <p style="margin:4px 0 0 0;">如需调整或停止，请联系脚本维护者。</p>
        </div>
    </div>
</body>
</html>"""


def send_email(html_content):
    """通过 QQ 邮箱 SMTP 发送邮件。"""
    if not CONFIG["password"]:
        print("[ERROR] 请先设置 QQ 邮箱 SMTP 授权码！")
        print("获取方式：QQ邮箱 -> 设置 -> 账户 -> POP3/SMTP服务 -> 开启并获取授权码")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"GitHub 每周速递 - {datetime.now().strftime('%Y.%m.%d')}"
    msg["From"] = CONFIG["sender"]
    msg["To"] = CONFIG["receiver"]
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    try:
        with smtplib.SMTP_SSL(CONFIG["smtp_host"], CONFIG["smtp_port"], timeout=15) as server:
            server.login(CONFIG["sender"], CONFIG["password"])
            server.sendmail(CONFIG["sender"], [CONFIG["receiver"]], msg.as_string())
        print("[OK] 邮件发送成功！")
        return True
    except Exception as e:
        print(f"[ERROR] 邮件发送失败: {e}")
        return False


def main():
    # 检查授权码
    env_pass = os.environ.get("QQ_SMTP_PASS", "")
    if env_pass:
        CONFIG["password"] = env_pass

    if not CONFIG["password"]:
        config_file = Path(__file__).parent / ".qq_smtp_config"
        if config_file.exists():
            CONFIG["password"] = config_file.read_text().strip()
            print("[INFO] 已从配置文件读取授权码")

    if not CONFIG["password"]:
        print("=" * 50)
        print("[!] 未设置 QQ 邮箱 SMTP 授权码")
        print("=" * 50)
        print()
        print("请通过以下任一方式设置：")
        print("  1. 环境变量: set QQ_SMTP_PASS=你的授权码")
        print("  2. 配置文件:  将授权码写入 .qq_smtp_config 文件")
        print()
        print("获取授权码: QQ邮箱 -> 设置 -> 账户 -> POP3/SMTP服务 -> 开启")
        print("=" * 50)

    # 1. 抓取热门仓库
    print("[INFO] 正在抓取 GitHub 本周热门项目...")
    repos = fetch_github_trending()
    if not repos:
        print("[ERROR] 未获取到任何项目")
        return 1

    print(f"[INFO] 获取到 {len(repos)} 个项目")

    # 2. 补充 topics + 中文翻译
    print("[INFO] 正在获取项目详情和中文翻译...")
    repos = enrich_repos(repos)

    # 3. 生成 HTML 邮件
    print("[INFO] 正在生成邮件...")
    html = generate_html(repos)

    # 4. 保存预览
    preview_path = Path(__file__).parent / f"digest_preview_{datetime.now().strftime('%Y%m%d')}.html"
    preview_path.write_text(html, encoding="utf-8")
    print(f"[INFO] 预览文件: {preview_path}")

    if not CONFIG["password"]:
        print("[INFO] 配置授权码后重新运行即可发送邮件")
        return 0

    # 5. 发送邮件
    return 0 if send_email(html) else 1


if __name__ == "__main__":
    sys.exit(main())
