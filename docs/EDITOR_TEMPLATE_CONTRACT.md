# Clip template and timeline contract

A show has a default template in `clip_templates.config_json`. A new clip projects the chosen template into a validated, durable timeline. Changing the default does not silently rewrite old edits. Use an explicit template application to update an existing cut.

A sample of the timeline fields (not a complete timeline):

```json
{
  "output": {"format": "portrait_9_16", "width": 1080, "height": 1920, "fps": 30},
  "export": {"quality": 19, "folderTemplate": "{profile}/{source}", "filenameTemplate": "{candidate}.mp4"},
  "captions": {
    "style": {
      "fontFamily": "Arial Black", "fontSize": 74, "outlineWidth": 6,
      "color": "#FFFFFF", "highlightColor": "#FFE14A", "outlineColor": "#111111",
      "verticalPosition": 76, "uppercase": false, "maxWordsPerCard": 6,
      "animation": "pop", "animationDurationMs": 120, "animationIntensity": 1.1
    }
  }
}
```

## Output validation

| Format | 720p | 1080p | 4k |
| --- | --- | --- | --- |
| `portrait_9_16` | 720×1280 | 1080×1920 | 2160×3840 |
| `portrait_4_5` | 720×900 | 1080×1350 | 2160×2700 |
| `square_1_1` | 720×720 | 1080×1080 | 2160×2160 |
| `landscape_16_9` | 1280×720 | 1920×1080 | 3840×2160 |

The timeline validator accepts an explicit resolution tier for standard formats. Without one, recognised width/height pairs are preserved and invalid pairs fall back to 1080p. The `source` format instead requires even dimensions between 2 and 7680 inclusive. FPS is bounded to 24–60 and export quality to 12–35.

The preview, ASS canvas, FFmpeg filters and output verification must use the validated dimensions and frame rate. Caption motion is represented by timed events; do not assume that a particular effect requires a single ASS transform. The export path templates support `{profile}`, `{source}`, `{candidate}` and `{candidate_id}`. Output components are sanitised under the configured destination.

Use `POST /api/templates/{template_id}/verify-render` to test a saved look with synthetic media. The check exposes stream properties, a proof frame and a playable video without creating a project clip. When changing the contract, update backend validation, frontend normalisation and round-trip tests together.
