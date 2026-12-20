# Design

The web app follows **Drive Ledger**, a version of the Ledger system (warm paper and off-black, Newsreader for reading, Geist Mono for numbers, rules over boxes) fitted to a file browser. The layout is the InFocus Drive one this project was forked from: a resizable sidebar with the folder tree, a two-row toolbar, a list or grid of files, and the viewer on top. Tokens live at the top of `app/static/app.css`. The token names (`--brand-green`, `--brand-fill`, …) were kept from the fork so every rule still maps; their values are below.

A file browser is a tool, so the screen leads with the **instrument** register: Geist for controls, Geist Mono for every size, date, count and column header. Newsreader is for the few things a person reads: the drive name, the folder title, sign-in and empty-state headings, dialog titles.

The Mac app (`mac/`, `Theme.swift`) uses the same tokens: 4px controls, 6px panels, rules over boxes, Newsreader for the wordmark and headlines, Geist for UI text, Geist Mono for numbers, paths and sentence-case labels. It bundles all three fonts (SIL OFL) in `mac/Resources/Fonts`. Status dots use `ok`/`danger`; blue stays on links and switches. The wordmark is the Drive's name alone in Newsreader, with no mark. The diagnostics block in Help is a dark code well in both themes.

## Color

| Role | Dark (default) | Light | Token |
|---|---|---|---|
| Canvas | `#0E0E0D` | `#F7F5EF` | `--background`, `--sb-bg` |
| Cards, inputs, menus | `#141413` | `#FBFAF6` | `--card`, `--popover`, `--sb-surface` |
| Hover, raised | `#1A1A18` | `#EFECE4` | `--secondary`, `--muted`, `--sb-hover` |
| Text | `#F2F0EA` | `#16161A` | `--foreground`, `--sb-hd` |
| Secondary text | ~55% ink | ~64% ink | `--muted-foreground`, `--sb-fg`, `--sb-dim` |
| Hairlines | ~8% ink | ~10% ink | `--border`, `--sb-br` |
| Strong rules (section and list tops) | ~18% ink | ~22% ink | `--border-strong` |
| Field borders (3:1) | ~42% ink | ~50% ink | `--input` |
| Accent (links, focus, selection, small marks) | `#4C8DFF` | `#2A63CC` | `--brand-green`, tints `--brand-green-a10…a30`, `--ring` |
| Primary buttons | `#F2F0EA` fill, `#0E0E0D` text | `#16161A` fill, `#F7F5EF` text | `--brand-fill`, `--on-brand` |
| Danger | `#EE5A4B` | `#BC2E23` | `--danger`, `--danger-text` |
| Warning | `#D9A23A` | `#8A5E12` | `--brand-amber` |
| OK | `#4FBF85` | `#1A7048` | `--ok` |

Blue stays under a few percent of any screen: links, focus outlines, the current-folder bar, the wordmark square, folder icons, selection washes. Red, green and amber are state only. The media viewer stays dark in both themes (`#090908`).

## Theme

The saved choice (`localStorage["ifd-theme"]`) is `system`, `light` or `dark`; with nothing saved the app follows `prefers-color-scheme`, and dark is the fallback. A small script in the `<head>` of `index.html`, `share.html` and `cli-authorize.html` sets `html.light`, `color-scheme` and the theme-color meta before first paint, and the critical inline style there uses the same canvas colors. The toolbar theme button cycles system → light → dark.

## Type

Fonts load from Google Fonts in each HTML page: Newsreader (400, 500, italic 400, optical sizes), Geist (400, 500), Geist Mono (400, 500).

- **Newsreader** (`--font-display`, `--font-hero`): the drive name (wordmark 21px/500), the sign-in headline (44–72px/400), the sign-in lede (20px), the current folder in the toolbar (24px), dialog titles (24px), empty-state titles (18px). Never set `opsz` by hand.
- **Geist** (`--font-sans`): buttons, inputs, file names, help text, menus.
- **Geist Mono** (`--font-mono`, `.mono`): sizes, dates, item counts, storage figures, column headers, sidebar section labels (`Folders`, `Recent`), settings section labels, code and keys.
- Labels are sentence case. No uppercase tracked labels, no eyebrow kickers above headings, no weights above 500.

## Shape, rules and motion

- `--radius` 4px for buttons, inputs, rows and chips; `--radius-lg` 6px for menus, dialogs, the viewer and panels; 0px for the file list. Full radius only for pills, avatars, dots and toggles.
- **Rules over boxes.** The file list has no card around it: a strong top rule, mono column headers, hairline rows. Empty and error states sit under a strong rule, left-aligned, with no box. Sidebar tools are plain rows that fill on hover. Boxes are for things you click or type into (buttons, inputs, the user card, tiles in grid view) and for overlays.
- Flat: no shadows, glows, gradients, glass or blur. Overlays sit on a flat scrim.
- Focus is `outline: 2px solid var(--ring)` with a 2px offset on everything. Inputs also turn their border blue.
- Controls are 36px tall, 44px on `(pointer: coarse)`.
- Hover and focus: 150ms `cubic-bezier(0.2, 0, 0, 1)`. Respect `prefers-reduced-motion`.

## Wordmark

A 12px accent square followed by the drive name in Newsreader 500. The name comes from Settings; the server fills it into every `[data-drive-name]` element and the page title.

## Copy

Say the concrete thing. Buttons say what happens. No exclamation marks. Copy stays generic to any Ugreen NAS: no InFocus, school or video-production wording.

## Cache-busting

Static assets are cached for a year. Bump the `?v=` query on every changed import in `index.html`, `share.html`, `cli-authorize.html` and the JS modules.
