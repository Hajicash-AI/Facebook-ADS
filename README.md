# Facebook Video Ad Intelligence

Scrape competitor Meta Ad Library pages, download local ad creatives, transcribe video ads with Whisper, and generate a static ad intelligence report.

This repo packages the workflow used to build two public demo reports:

- Coffee Ads Report: `examples/coffee-ads-report/`
- Real Estate Ads Report: `examples/real-estate-ads-report/`

## What It Does

1. Pulls competitor ads from Facebook/Instagram Ad Library URLs through Apify.
2. Downloads available videos and images locally before CDN URLs expire.
3. Transcribes downloaded MP4 files through OpenAI Whisper.
4. Writes raw JSON, CSV swipefile, summary markdown, and an HTML report.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Fill in:

```env
APIFY_API_TOKEN=...
OPENAI_API_KEY=...
```

## Run

```bash
python -m src.ad_intelligence.run --config configs/real-estate-ads-report.json --max-items 100
```

Outputs are written to:

```text
results/{slug}/
  raw/
  creatives/images/
  creatives/videos/
  ad-swipefile.csv
  summary.md
  report.html
```

## Config Shape

```json
{
  "project_name": "Real Estate Ads Report",
  "slug": "real-estate-ads-report",
  "pages": [
    {
      "name": "Competitor Name",
      "url": "https://www.facebook.com/ads/library/?..."
    }
  ]
}
```

## Notes

- Facebook CDN creative URLs can expire quickly; scrape and download in one run.
- Whisper has a file-size limit, so very large MP4s may need preprocessing.
- Never commit `.env` or API keys.
- Respect Meta, Apify, OpenAI, and advertiser terms when using scraped data.

