# Design

Ugreen Drive uses the **InFocus Drive layout in blue**. Its layout, type, components and dark neutrals are those of InFocus Drive, the project this one was forked from, with InFocus Green replaced by one blue. The layout is a resizable sidebar with Recent, the folder tree and dashed action buttons; a two-row toolbar; the file list as a bordered panel with a header row; and the viewer on top. Tokens live at the top of `app/static/app.css`. The token names (`--brand-green`, `--brand-fill`, …) are kept from the fork so every rule still maps. Their values are below.

The Mac app (`mac/`, `Theme.swift`) follows the same look: the same neutrals, the same blue on links, switches and primary buttons, Lexend for text and Geist Mono for numbers.

## Color

| Color | Token | Use |
| --- | --- | --- |
| Ink `#0F1011` | `--background` (dark), `--ink`, `--sb-bg` | Page and sidebar canvas. `--card`, `--secondary` and `--muted` are slightly raised Ink. The neutrals carry a faint cool tint (hue 220), where InFocus's are faintly green. |
| Blue fill `#2A63CC` | `--brand-fill` (`--primary`) | Primary buttons and the active sidebar item, always with Soft White text (`--on-brand`, 4.9:1). Hover `#2457B8` (`--brand-fill-hover`), press `#1F4FA8`. |
| Blue on dark `#4C8DFF` | `--brand-green` (flips to `#2A63CC` in light) | Text, links, folder icons, small marks. The tints `--brand-green-a10…a30` are for selection washes, never for a solid large fill. |
| Soft White `#EAECEF` | `--foreground` (dark), `--on-brand`, `--sb-hd` | Text on dark and on blue and Danger fills. Never pure `#FFFFFF` for text. |
| Record Red `#EE3A2A` | `--brand-red` | A tiny rec or live dot only. |
| Danger `#C21F3A` / `#FF7A8A` | `--danger`, `--danger-text` | Destructive fills on a final confirm; error text, icons and borders. |

Light theme (`.light`): paper `#F4F5F6`, white cards, text `#0F1011`, blue `#2A63CC` for text and fills. The semantic HSL triplets (`--background`, `--border`, `--input`, …) are defined under `:root` for dark and `.light` for light, and the sidebar has its own `--sb-*` set in each. Use these tokens instead of new color literals. There is no green anywhere.

## Type

- **Lexend** (`--font-sans`, `--font-display`) for everything people read: the wordmark and headings in SemiBold with tight tracking (−0.02em), body in Regular, section labels (RECENT, FOLDERS, INSTALL) in ALL CAPS Medium with wide tracking.
- **Geist Mono** (`--font-mono`) only for data: sizes, dates in columns, counts, column headers, commands, paths, speeds.
- Both load from Google Fonts with a `<link>` in each HTML page. No italics in the UI, except in rendered Markdown.
- The wordmark is the Drive's own name (`DRIVE_NAME`, e.g. "Neel Drive") in Lexend SemiBold: 18px in the sidebar, 24px on the loading screen. There is no logo image and no mark.

## Shape and space

- One small radius everywhere: `--radius` 6px, `--radius-sm` 4px. Circles only for avatars, dots, spinners and toggles.
- Flat: no gradients, drop shadows, glass or blur.
- The file list is a panel with a 1px border, a header row in Geist Mono and hairline rows. The sidebar action buttons (Connect in Finder, Mac app & CLI, Speed test, Settings, UGOS control panel) have dashed borders.
- Transitions run 150–300ms on `--ease-out`. `prefers-reduced-motion` turns them off.

## Components

- **Sidebar:** the wordmark, the Local network / Remote pill, Recent, the folder tree, the volume meter, the dashed tools and the user card. On phones it's a drawer, and opening a tool closes it.
- **Toolbar:** folder title in Lexend SemiBold with the path menu, search, refresh and theme on row one. Row two has Upload (the only blue fill), New folder, the item count, sort, hidden files, select and the list/grid switch. At 780px and below, search drops to its own row.
- **File list:** folders in blue, file icons in secondary text, sizes and dates in mono. At 780px and below the list drops Kind and Modified.
- **Empty and no-match states:** a bordered panel the width of the list with the icon, heading, one or two lines of text and the actions centered.
- **Mac app & CLI dialog:** the Mac install command for this Drive's address, the `ugd` install lines for macOS / Linux and Windows, `ugd login --server <address>`, a note for AI agents (`ugd help agents`), and the signed-in Macs and terminals with Revoke. The address comes from `PUBLIC_BASE_URL` or the page's origin and is never hardcoded.
- **Device sign-in page** (`cli-authorize.html`): centered on the page, copy says "this device".
- **Setup, settings and share pages** use the same tokens, inputs and buttons.

## Copy

Say the concrete thing. Buttons say what happens. No exclamation marks. Copy stays generic to any Ugreen NAS: no InFocus, school or video-production wording.

## Cache-busting

Static assets are cached for a year. Bump the `?v=` query on every changed import in `index.html`, `share.html`, `cli-authorize.html` and the JS modules. Use one key for the whole release (currently `20261228-instant`).
