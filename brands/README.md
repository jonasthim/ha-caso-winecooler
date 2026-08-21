# Brand assets

Home Assistant sources integration icons from the
[`home-assistant/brands`](https://github.com/home-assistant/brands)
repository, not from the integration itself. Without an entry there, this
integration shows a placeholder icon in both Home Assistant and HACS.

These files are staged here ready to be submitted. They are not used by the
integration at runtime and are not shipped to users.

## What is here

```
custom_integrations/caso/icon.png      256x256
custom_integrations/caso/icon@2x.png   512x512
```

Both are RGBA with a transparent background, trimmed of surplus transparent
space and centred on a square canvas, as the brands repository requires.

## This is a generic icon, not the manufacturer's logo

It is a plain dual-zone wine cooler drawn for this project: a cabinet, a
divider marking the two zones, and a bottle in each. It deliberately does
**not** reproduce or imitate CASO's own logo or brand marks, because those
belong to CASO and using them would misrepresent the origin of this
unofficial integration.

If you would rather ship the manufacturer's actual mark, that is CASO's to
grant — ask them, and replace these files with what they provide.

## Submitting

Fork `home-assistant/brands`, copy the `custom_integrations/caso/` directory
into the same path there, and open a pull request. The domain directory name
must match `manifest.json`'s `domain` exactly (`caso`). Their CI checks the
dimensions, transparency and trimming, so it will tell you if anything is
off.

## Regenerating

The icon is drawn programmatically rather than hand-edited, so it can be
changed by editing the drawing code and re-running it — colours, proportions
and the zone divider are all parameters. The script lives in the project
history alongside this directory.
