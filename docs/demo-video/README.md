# Demo GIF source

This folder holds the [Remotion](https://www.remotion.dev) project that makes `docs/demo.gif` and the
Claude Desktop extension icon (`extension/icon.png`).
It is not part of the Python package.

To rebuild the GIF you need Node 18 or later and `ffmpeg`:

```sh
cd docs/demo-video
npm ci
npm run build    # renders out/demo.mp4, then writes ../demo.gif
npm run studio   # optional: preview and tweak in the browser
npm run icon     # renders the extension icon to ../../extension/icon.png
```

All scenes are in `src/Demo.tsx`. The results it shows were copied from real runs of
`validate_identifiers` and `reconcile_catalogue` on `examples/messy_catalogue.csv`
(December 2026). If the tools' output changes, update the `VALIDATION`, `COUNTS` and
suggestion-card values to match.

The background is deliberately static: a moving background changes every pixel in
every frame and makes the GIF several times larger.
