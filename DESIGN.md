# MediMind AI design system

Written from the shipped Phase 1 build. Tokens live in
`frontend/src/index.css` (`@theme`); this document records why they
were chosen so later phases extend the same world.

## Colour strategy: restrained, committed header

Operate surface: tinted neutrals plus one committed accent, with the
deep petrol header band owning a whole region.

| Token | Value | Role |
| --- | --- | --- |
| `--color-ink` | `#0b2b36` | Petrol navy: header band, headings |
| `--color-mist` | `#e9f1ee` | Page ground, tinted from the teal world |
| `--color-brand-600` | `#0f7a66` | Primary accent: avatars, focus, links |
| `--color-brand-700` | `#0c6354` | Primary actions: send button, user bubbles |
| `--color-brand-900` | `#083f38` | Safety-promise card ground |
| `--color-brand-50/100` | `#eefaf6` / `#d6f2e9` | Tinted fills, rings, hover grounds |

Rules: no gradients, no glass blur. Semantic red appears only for
emergency content. Secondary text on coloured surfaces is tinted from
the same hue (brand-100/200 on brand-900), never generic grey.

## Typography

Self-hosted variable fonts via Fontsource (no third-party requests):

- Display: **Sora Variable** (`--font-display`) for headings and the
  wordmark. Geometric with a point of view; headings use
  `tracking-tight` and `text-balance`.
- Body: **Manrope Variable** (`--font-sans`) for UI text and chat.
  Weights carry hierarchy (labels bold, secondary text regular).
- Numerals in timestamps and the character count use
  `tabular-nums` (`font-variant-numeric`).

## Shape and depth

- Panels: `rounded-[24px]` to `rounded-[28px]`. Composer: full pill.
  Send control: 44px circle. Shape signals conversation vs information.
- Depth: `--shadow-panel` (offset, soft blur) on the chat panel and
  safety card only; `--shadow-lift` on the send button and empty-state
  emblem. Everything else sits flat.
- Identity motif: the medical cross, filled, inside rings or tiles.
  It appears in the logo, chat avatars, and the empty-state emblem
  (concentric rings = verified-source layers). No other decoration.

## Layout contract

- Desktop (lg+): two columns in one stretched grid row. The info rail
  and the chat panel measure the same height (verified: 983px = 983px
  at 1440×900). The rail is a full-height flex column: intro, feature
  rows (flex-1), safety promise, emergency card pinned to the bottom
  with `mt-auto`. No void under either column.
- Chat panel interior: header, disclaimer strip, flexible log,
  composer pinned to the panel bottom (`mt-auto` plus a growing log),
  so the message bar never floats mid-panel.
- Mobile: chat first (info rail below), panel height capped to
  `100dvh - 168px` with the log scrolling internally; composer visible
  without scrolling; 44px minimum tap targets; no horizontal overflow
  at 390px (verified by measurement).
- Empty state: `min-h-full` centered column with a `shrink-0` emblem,
  so it can never be compressed or clipped under the disclaimer strip.

## Motion and browser chrome

- One authored moment: new messages ease in once
  (`msg-in`, 0.32s exponential ease-out). Typing indicator loops only
  while awaiting a reply. All motion stills under
  `prefers-reduced-motion: reduce`.
- Themed browser surfaces: teal text selection, teal caret, thin
  tinted scrollbar in the log, 2px teal `:focus-visible` outline.

## Icons

Authored inline SVGs in one stroke style (1.8px, round caps):
shield-check, book, chat bubble, info, alert-triangle, trash,
arrow-up, arrow-right, check, plus the filled cross. Every icon is
`aria-hidden`; icon-only buttons carry an accessible name.

## Accessibility floor

WCAG AA contrast targets (white on brand-700; brand-950 on brand-50),
visible labels, `role="log"` live region, landmarks with a single h1
and no skipped levels, keyboard-operable controls in visual order.

## Review captures

`.impeccable/review/desktop.png` (1440×900) and
`.impeccable/review/mobile.png` (390×844) were captured from the dev
server after the Phase 1 build. They are review evidence only; no
raster imagery ships in the product UI.
