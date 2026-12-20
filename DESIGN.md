# Design

The web app follows **Drive Blue**: a polished drive layout (a filled primary action, tidy panels, careful empty, loading and error states, mono for data) on the owner's Ledger palette and type (warm off-black and paper, Newsreader for titles, Geist for UI, Geist Mono for numbers and labels, flat, small radii). Blue is the only brand color. The layout is a resizable sidebar with the folder tree, a toolbar, a list or grid of files, and the viewer on top. Tokens live at the top of `app/static/app.css`. The token names (`--brand-green`, `--brand-fill`, …) were kept from the fork so every rule still maps; their values are below. The Mac app (`mac/`, `Theme.swift`) is on Drive Blue too, with the same colors: the blue-filled primary button and progress bars, light blue for links, icons and the connected Finder card, 6px buttons, inputs and panels with 4px chips, panel borders in `--line-strong`, Geist Mono UPPERCASE section labels, Newsreader for the wordmark (the Drive's name alone) and headlines. It bundles the three fonts (SIL OFL) in `mac/Resources/Fonts`. Status dots use `ok`/`danger`. Finished uploads show no bar, so no colored rule sits on a row's hairline. The diagnostics block in Help is a dark code well in both themes.

## Color

One blue, used with intent: **filled** (`--brand-fill`) for the one primary action and the current place, **light** (`--brand-green`) for links, icons, folder icons and focus. Everything else is neutral. Green, amber and red are state only (dots, checks, errors). No gradients, shadows, glass, glow or blur.

| Role | Dark (default) | Light | Token |
|---|---|---|---|
| Canvas | `#0E0E0D` | `#F7F5EF` | `--background` |
| Sidebar canvas | `#0B0B0A` | `#F1EEE6` | `--sb-bg` |
| Raised: cards, inputs, menus, dialogs | `#141413` | `#FBFAF6` | `--card`, `--popover`, `--sb-surface` |
| Raised 2: hover, secondary buttons | `#1A1A18` | `#EFECE4` | `--secondary`, `--muted`, `--sb-hover` |
| Text | `#F2F0EA` | `#16161A` | `--foreground`, `--sb-hd` |
| Secondary text | ~55% ink | ~64% ink | `--muted-foreground`, `--sb-dim` |
| Disabled text (only) | 28% ink | 28% ink | `--disabled` |
| Hairlines, row dividers | ~8% ink | ~10% ink | `--border`, `--sb-br` |
| Panel borders, the toolbar rule | 18% ink | 22% ink | `--line-strong`, `--border-strong` |
| Field borders (3:1) | ~42% ink | ~50% ink | `--input` |
| Blue fill: primary button, current-place bar | `#2A63CC`, `#F2F0EA` text (4.9:1); hover `#2457B8` | `#2A63CC`, white text; hover `#1F4FA8` | `--brand-fill`, `--brand-fill-hover`, `--brand-fill-press`, `--on-brand` |
| Blue: links, icons, focus | `#4C8DFF` (hover `#6FA3FF`) | `#2A63CC` | `--brand-green`, `--brand-green-deep`, `--ring`; washes `--brand-green-a10…a30` |
| Danger text, quiet destructive buttons | `#EE5A4B` | `#BC2E23` | `--danger`, `--danger-text` |
| Danger fill (final confirm only) | `#C8392C` | `#BC2E23` | `--danger-fill`, `--on-danger` |
| Warning | `#D9A23A` | `#8A5E12` | `--brand-amber` |
| OK | `#4FBF85` | `#1A7048` | `--ok` |

The media viewer stays dark in both themes (`#090908`), with its greys taken from the ink ramp.

## Theme

The saved choice (`localStorage["ifd-theme"]`) is `system`, `light` or `dark`; with nothing saved the app follows `prefers-color-scheme`, and dark is the fallback. A small script in the `<head>` of `index.html`, `share.html` and `cli-authorize.html` sets `html.light`, `color-scheme` and the theme-color meta before first paint, and the critical inline style there uses the same canvas colors. The toolbar theme button cycles system → light → dark.

## Type

Fonts load from Google Fonts with `<link>` in each HTML page: Newsreader (400, 500, italic 400, optical sizes), Geist (400, 500, 600), Geist Mono (400, 500).

- **Newsreader** (`--font-display`, `--font-hero`): the wordmark (18px/500), the current folder in the toolbar, dialog titles, setup and sign-in headings, empty-state headings (22px/400). The browser picks the optical size; never set `opsz`.
- **Geist** (`--font-sans`): UI and body. Buttons and rows 13px/500, file names 13.5px/500, body 13.5–15px/400. Rendered Markdown is Geist 15px/1.65 with 600 headings.
- **Geist Mono** (`--font-mono`): sizes, dates, counts, speeds, IDs, paths and column headers (sentence case, tabular numbers).
- **Section labels** (sidebar groups, settings sections, panel and tile captions): Geist Mono 500, 11px, UPPERCASE, +0.08em, secondary text. Column headers and inline labels stay mono sentence case.
- No italics outside rendered Markdown.

## Shape and space

- `--radius` 6px for buttons, inputs, tiles, panels, menus and dialogs; `--radius-sm` 4px for chips, checkboxes and small icon buttons. Full radius only for avatars, dots, spinners, toggles and the status pill.
- Square plates: the file list, header bands and the viewer chrome.
- Panels and tiles: 1px `--line-strong` on raised. Rows inside are separated by `--border` hairlines.
- **One rule per edge.** The file list sits directly under the toolbar's rule and its column headers have no top border. Empty and error states have no rule of their own. Never stack a full-width rule and an inset one.
- **One gutter.** Everything in the main column shares the toolbar's left and right gutter: 24px, 16px at 780px and below.
- Spacing comes from the scale 4, 8, 12, 16, 20, 24, 32, 48; step it at breakpoints, never with `clamp()`. Controls are 36px tall, 44px on `(pointer: coarse)`.
- Size sections to their content: no padded-out empty panels, no half-empty columns.

## Components

- **Wordmark:** the drive name alone in Newsreader 500 18px. No square or mark. The name comes from Settings; the server fills it into every `[data-drive-name]` element and the page title.
- **Favicon and touch icon:** a rounded ink tile (`#0E0E0D`) with a two-bay drive glyph in `#4C8DFF`, the same art as `site/favicon.svg`. It is the only place a mark appears.
- **Buttons:** primary = blue fill with `--on-brand` text, one per view (the toolbar's Upload; the empty folder's Upload is secondary). Secondary = raised-2 fill with a `--line-strong` border. Quiet danger = danger text and border; the danger fill is for the final confirm only. Disabled = raised fill, `--disabled` text, default cursor, no opacity fade.
- **Sidebar:** sidebar canvas; rows fill raised-2 on hover; the current share or folder has the raised-2 fill, text color, a blue icon and a 2px `--brand-fill` bar on the inner left edge. Section labels use the label style.
- **Toolbar:** one row of title and tools plus the action bar at 768px and up. On phones (560px and below) it is two rows: menu, up, the folder title and the tools, with search folded to a 36px field that opens over the row while it has focus or a query; then the action bar on one line that scrolls sideways if it has to. One bottom rule.
- **File list:** hairline rows, mono column headers, sizes and dates in mono, folder icons blue, file icons secondary. Selected rows get the blue wash. At 780px and below the list drops Kind and Modified, and file names wrap to two lines instead of an ellipsis.
- **Inputs:** raised fill, 1px `--input` border, 6px radius; focus turns the border blue and shows the focus outline; errors use the danger border and a message below.
- **Dialogs and menus:** raised, 1px border, 6px radius, flat on a scrim.
- **Empty, no-match and error states:** centered on both axes in the space they own (the list area for a folder, the page for errors), max-width 420px: a 32px icon in secondary text, a Newsreader 22px heading, one or two lines of body, then the actions centered. No rule, no box.
- **Device sign-in page** (`cli-authorize.html`, used by the Mac app and `ugd login`): the consent panel is centered on the page and its copy says "this device".
- **Loading:** flat blocks that breathe from 1 to 0.55 opacity over 1.6s. No shimmer.

## Focus, touch and motion

- Focus is `outline: 2px solid var(--ring)` with a 2px offset on everything. No box-shadow rings.
- Text contrast at least 4.5:1; borders of inputs and meaningful icons at least 3:1.
- Hover fills that would stick after a tap sit inside `@media (hover: hover)`.
- Transitions 150–250ms `cubic-bezier(0.2, 0, 0, 1)` on color, background and opacity. Respect `prefers-reduced-motion`.

## Copy

Say the concrete thing. Buttons say what happens. No exclamation marks. Copy stays generic to any Ugreen NAS: no InFocus, school or video-production wording.

## Cache-busting

Static assets are cached for a year. Bump the `?v=` query on every changed import in `index.html`, `share.html`, `cli-authorize.html` and the JS modules. Use one key for the whole release (currently `20261220-blue`).
