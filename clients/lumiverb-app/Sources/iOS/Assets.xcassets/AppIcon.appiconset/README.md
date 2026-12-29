# App Icon

`AppIcon.png` is the iPhone and iPad app's icon: one 1024×1024 PNG with no
transparency. Xcode makes every size from it at build time, and the system
makes the Dark, Clear and Tinted looks from it and adds the glass edge itself,
so the picture is flat: no shadows, glows or rounded corners drawn in.

The drawing it comes from is `clients/lumiverb-app/Design/AppIcon.svg`. After
changing the drawing, make the picture again (from `clients/lumiverb-app`):

```bash
rsvg-convert -w 1024 -h 1024 Design/AppIcon.svg | magick - -alpha off -strip PNG24:Sources/iOS/Assets.xcassets/AppIcon.appiconset/AppIcon.png
```

`tests/test_app_icon.py` checks that the icon set names its picture and that
the picture is the right size and has no transparency.
