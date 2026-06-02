# Skill: Facebook Video Ad Intelligence

Use this skill when the user wants to research competitor Facebook/Instagram ads, save creatives locally, transcribe video scripts, and build a swipefile/report.

## Workflow

1. Ask for competitor Facebook Ad Library URLs or page/search URLs.
2. Create a JSON config with `project_name`, `slug`, and `pages`.
3. Run:

```bash
python -m src.ad_intelligence.run --config configs/your-config.json
```

4. Review:

```text
results/{slug}/ad-swipefile.csv
results/{slug}/summary.md
results/{slug}/report.html
results/{slug}/creatives/
```

## Required Keys

- `APIFY_API_TOKEN`
- `OPENAI_API_KEY`

## Important

Download creatives immediately after scraping because Facebook CDN URLs are temporary.

