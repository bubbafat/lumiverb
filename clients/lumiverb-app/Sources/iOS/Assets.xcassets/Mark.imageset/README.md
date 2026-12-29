# Mark

The app icon's drawing, for the two places it shows inside the app: the sign-in
screen and a server with no library yet (`Sources/iOS/BrandMark.swift`, which
also rounds its corners).

The three pictures come from `clients/lumiverb-app/Design/AppIcon.svg`. After
changing the drawing, make them again (from `clients/lumiverb-app`):

```bash
for size in 96:Mark 192:Mark@2x 288:Mark@3x; do rsvg-convert -w ${size%%:*} -h ${size%%:*} Design/AppIcon.svg | magick - -alpha off -strip PNG24:Sources/iOS/Assets.xcassets/Mark.imageset/${size##*:}.png; done
```

`tests/test_app_theme.py` checks that each is there and square.
