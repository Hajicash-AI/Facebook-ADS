from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import requests

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

APIFY_API = "https://api.apify.com/v2"
META_PAGE_ACTOR = "curious_coder/facebook-ads-library-scraper"
OPENAI_TRANSCRIPTION_URL = "https://api.openai.com/v1/audio/transcriptions"
WHISPER_LIMIT_BYTES = 24 * 1024 * 1024

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.facebook.com/",
    "Accept": "image/avif,image/webp,image/apng,image/*,video/mp4,video/*,*/*;q=0.8",
}

CSV_FIELDS = [
    "competitor",
    "platform",
    "advertiser",
    "ad_id",
    "ad_library_url",
    "creative_type",
    "ads_count",
    "ad_copy",
    "headline",
    "description",
    "cta",
    "landing_url",
    "start_date",
    "end_date",
    "is_active",
    "local_video_path",
    "local_image_paths",
    "transcript",
    "transcript_status",
    "source_url",
]


def load_env() -> None:
    for candidate in (Path(".env"), Path.cwd().parent / ".env"):
        if candidate.exists():
            for line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
                if "=" not in line or line.strip().startswith("#"):
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def slugify(value: Any, fallback: str = "item") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip("-")
    return slug[:120] or fallback


def run_actor(page: dict[str, str], token: str, max_items: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    actor_id = META_PAGE_ACTOR.replace("/", "~")
    payload = {"urls": [{"url": page["url"]}], "maxItems": max_items}
    response = requests.post(
        f"{APIFY_API}/acts/{actor_id}/runs",
        params={"waitForFinish": 120},
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
        timeout=180,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"Apify start failed for {page['name']}: HTTP {response.status_code} {response.text[:500]}")
    run = response.json()["data"]
    while run.get("status") not in {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}:
        time.sleep(10)
        run = requests.get(
            f"{APIFY_API}/actor-runs/{run['id']}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=90,
        ).json()["data"]
    if run.get("status") != "SUCCEEDED":
        raise RuntimeError(f"Apify run failed for {page['name']}: {run.get('status')}")
    dataset = run["defaultDatasetId"]
    items = requests.get(
        f"{APIFY_API}/datasets/{dataset}/items",
        params={"clean": "true", "format": "json"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=120,
    ).json()
    return items, run


def text_at(data: dict[str, Any], *keys: str) -> str:
    cur: Any = data
    for key in keys:
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(key)
    return "" if cur is None else str(cur).strip()


def image_urls(snapshot: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for collection in ("images", "extra_images"):
        for item in snapshot.get(collection) or []:
            if isinstance(item, dict):
                url = item.get("original_image_url") or item.get("resized_image_url")
                if url:
                    urls.append(url)
    for video in snapshot.get("videos") or []:
        if isinstance(video, dict) and video.get("video_preview_image_url"):
            urls.append(video["video_preview_image_url"])
    return list(dict.fromkeys(urls))


def video_urls(snapshot: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for collection in ("videos", "extra_videos"):
        for item in snapshot.get(collection) or []:
            if isinstance(item, dict):
                url = item.get("video_hd_url") or item.get("video_sd_url")
                if url:
                    urls.append(url)
    return list(dict.fromkeys(urls))


def download(url: str, path: Path, expect_mp4: bool = False) -> tuple[bool, str]:
    if path.exists() and path.stat().st_size > 1024:
        return True, "exists"
    try:
        with requests.get(url, headers=HEADERS, timeout=120, stream=True, allow_redirects=True) as response:
            if response.status_code != 200:
                return False, f"http_{response.status_code}"
            tmp = path.with_suffix(path.suffix + ".tmp")
            with tmp.open("wb") as handle:
                for chunk in response.iter_content(65536):
                    if chunk:
                        handle.write(chunk)
            if tmp.stat().st_size <= 1024:
                tmp.unlink(missing_ok=True)
                return False, "too_small"
            if expect_mp4:
                with tmp.open("rb") as probe:
                    if b"ftyp" not in probe.read(64):
                        tmp.unlink(missing_ok=True)
                        return False, "not_mp4"
            tmp.replace(path)
            return True, "downloaded"
    except Exception as exc:
        return False, f"error:{str(exc)[:120]}"


def transcribe(path: Path, openai_key: str) -> tuple[str, str]:
    if not openai_key:
        return "", "no_openai_key"
    if path.stat().st_size > WHISPER_LIMIT_BYTES:
        return "", "too_large_for_direct_whisper"
    try:
        with path.open("rb") as handle:
            response = requests.post(
                OPENAI_TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {openai_key}"},
                files={"file": (path.name, handle, "video/mp4")},
                data={"model": "whisper-1", "language": "en"},
                timeout=180,
            )
    except Exception as exc:
        return "", f"request_error:{str(exc)[:100]}"
    if response.status_code == 200:
        return response.json().get("text", "").strip(), "transcribed"
    return "", f"http_{response.status_code}:{response.text[:120]}"


def bucket(row: dict[str, str]) -> str:
    text = " ".join([row.get("ad_copy", ""), row.get("headline", ""), row.get("description", ""), row.get("transcript", "")]).lower()
    if any(term in text for term in ("free", "trial", "discount", "guarantee", "offer")):
        return "Offer / incentive"
    if any(term in text for term in ("lead", "seller", "appointment", "prospect")):
        return "Lead generation"
    if any(term in text for term in ("coffee", "subscription", "delivered", "roasted", "beans")):
        return "Coffee / subscription"
    return "General creative"


def normalize(items: list[tuple[dict[str, str], dict[str, Any]]], out_dir: Path, openai_key: str) -> list[dict[str, str]]:
    video_dir = out_dir / "creatives" / "videos"
    image_dir = out_dir / "creatives" / "images"
    video_dir.mkdir(parents=True, exist_ok=True)
    image_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for page, ad in items:
        snapshot = ad.get("snapshot") or {}
        ad_id = str(ad.get("ad_archive_id") or ad.get("ad_id") or "")
        key = (page["name"], ad_id)
        if key in seen:
            continue
        seen.add(key)
        images = image_urls(snapshot)
        videos = video_urls(snapshot)
        creative_type = "video" if videos else ("image" if images else str(snapshot.get("display_format") or "unknown").lower())
        base_name = f"{slugify(page['name'])}_{slugify(ad_id)}"

        local_images: list[str] = []
        for idx, url in enumerate(images, start=1):
            path = image_dir / f"{base_name}_{idx:02d}.jpg"
            ok, _status = download(url, path)
            if ok:
                local_images.append(str(path.relative_to(out_dir)))

        local_video = ""
        transcript = ""
        transcript_status = "no_video_url"
        for url in videos[:1]:
            path = video_dir / f"{base_name}.mp4"
            ok, status = download(url, path, expect_mp4=True)
            if ok:
                local_video = str(path.relative_to(out_dir))
                transcript, transcript_status = transcribe(path, openai_key)
            else:
                transcript_status = f"video_download_{status}"

        rows.append({
            "competitor": page["name"],
            "platform": ", ".join(ad.get("publisher_platform") or []),
            "advertiser": str(ad.get("page_name") or page["name"]),
            "ad_id": ad_id,
            "ad_library_url": str(ad.get("ad_library_url") or f"https://www.facebook.com/ads/library/?id={ad_id}"),
            "creative_type": creative_type,
            "ads_count": str(ad.get("collation_count") or ""),
            "ad_copy": text_at(snapshot, "body", "text") or text_at(snapshot, "body"),
            "headline": text_at(snapshot, "title"),
            "description": text_at(snapshot, "link_description"),
            "cta": text_at(snapshot, "cta_text") or text_at(snapshot, "cta_type"),
            "landing_url": text_at(snapshot, "link_url") or str(ad.get("url") or ""),
            "start_date": str(ad.get("start_date") or ""),
            "end_date": str(ad.get("end_date") or ""),
            "is_active": str(ad.get("is_active") or ad.get("isActive") or ""),
            "local_video_path": local_video,
            "local_image_paths": ";".join(local_images),
            "transcript": transcript,
            "transcript_status": transcript_status,
            "source_url": page["url"],
        })
    return rows


def write_csv(rows: list[dict[str, str]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_summary(rows: list[dict[str, str]], runs: list[dict[str, Any]], path: Path) -> None:
    cost = sum(float(run.get("usageTotalUsd") or 0) for run in runs)
    lines = [
        f"# {path.parent.name} Summary",
        "",
        f"- Rows: {len(rows)}",
        f"- Videos downloaded: {sum(1 for row in rows if row['local_video_path'])}",
        f"- Images saved: {sum(1 for row in rows if row['local_image_paths'])}",
        f"- Transcribed videos: {sum(1 for row in rows if row['transcript_status'] == 'transcribed')}",
        f"- Apify usageTotalUsd: ${cost:.4f}",
        "",
        "## Competitors",
    ]
    counts = Counter(row["competitor"] for row in rows)
    for name, count in counts.most_common():
        lines.append(f"- {name}: {count}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_html(project_name: str, rows: list[dict[str, str]], path: Path) -> None:
    cards = []
    for row in rows:
        media = ""
        if row["local_video_path"]:
            media = f'<video src="{html.escape(row["local_video_path"])}" controls muted playsinline preload="metadata"></video>'
        elif row["local_image_paths"]:
            media = f'<img src="{html.escape(row["local_image_paths"].split(";")[0])}" alt="">'
        cards.append(f"""
        <article class="card">
          <div class="media">{media}</div>
          <div class="body">
            <div class="tags"><span>{html.escape(row["competitor"])}</span><span>{html.escape(row["creative_type"].upper())}</span><span>{html.escape(bucket(row))}</span></div>
            <h3>{html.escape(row["headline"] or "Untitled ad")}</h3>
            <p>{html.escape(row["ad_copy"] or row["description"] or "")}</p>
            <dl><dt>Ad</dt><dd><a href="{html.escape(row["ad_library_url"])}" target="_blank" rel="noreferrer">{html.escape(row["ad_id"])}</a></dd></dl>
            <details><summary>Transcript</summary><p>{html.escape(row["transcript"] or row["transcript_status"])}</p></details>
          </div>
        </article>""")

    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(project_name)}</title>
<style>
body{{margin:0;font-family:Inter,Arial,sans-serif;background:#111;color:#f8f3ea}}a{{color:#f5c76d}}.hero{{padding:64px 6vw;background:#20150f}}h1{{font-size:clamp(34px,6vw,76px);line-height:1;margin:0 0 18px}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:22px;padding:32px 6vw}}.card{{background:#1c1c1c;border:1px solid #333;border-radius:8px;overflow:hidden}}.media{{background:#050505;aspect-ratio:9/12;display:grid;place-items:center}}video,img{{width:100%;height:100%;object-fit:cover}}.body{{padding:18px}}.tags{{display:flex;gap:8px;flex-wrap:wrap}}.tags span{{font-size:12px;border:1px solid #555;padding:4px 8px;border-radius:99px}}dt{{color:#aaa}}dd{{margin:0 0 12px}}
</style></head><body>
<header class="hero"><p>Meta Ad Library Creative Intelligence</p><h1>{html.escape(project_name)}</h1><p>{len(rows)} ads captured with local creatives and transcripts where available.</p></header>
<main class="grid">{''.join(cards)}</main>
</body></html>"""
    path.write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--max-items", type=int, default=1000)
    parser.add_argument("--output-root", default="results")
    args = parser.parse_args()

    load_env()
    token = required_env("APIFY_API_TOKEN")
    openai_key = os.environ.get("OPENAI_API_KEY", "")
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    slug = slugify(config.get("slug") or config["project_name"])
    out_dir = Path(args.output_root) / slug
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    all_items: list[tuple[dict[str, str], dict[str, Any]]] = []
    runs: list[dict[str, Any]] = []
    for page in config["pages"]:
        print(f"[Meta] {page['name']}")
        items, run = run_actor(page, token, args.max_items)
        (raw_dir / f"{slugify(page['name'])}_items.json").write_text(json.dumps(items, indent=2), encoding="utf-8")
        (raw_dir / f"{slugify(page['name'])}_run.json").write_text(json.dumps(run, indent=2), encoding="utf-8")
        all_items.extend((page, item) for item in items)
        runs.append(run)

    rows = normalize(all_items, out_dir, openai_key)
    write_csv(rows, out_dir / "ad-swipefile.csv")
    write_summary(rows, runs, out_dir / "summary.md")
    write_html(config["project_name"], rows, out_dir / "report.html")
    print(f"Report: {out_dir / 'report.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
