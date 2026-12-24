---
name: "Groww Pulse Fintech"
description: "Clean, modern fintech light-mode design system with crisp white surfaces, soft gray cards, and a single accessible emerald-green accent."
---

## Overview

Groww Pulse Fintech is an internal product-operations design language built for clarity, speed of scanning, and confident publishing decisions. The interface pairs a pure white canvas with soft neutral-gray cards, generous breathing room, and a single disciplined emerald-green accent so data hierarchy and semantic sentiment signals stand out immediately without visual noise.

## Colors

A high-contrast light-mode palette anchored on pure white (`#FFFFFF`) and soft neutral gray containers (`#F6F7F9`, `#F0F2F5`), paired with an accessible Groww emerald-green primary (`#006648` / `#00825C`). Semantic status colors—green for positive/validated, amber for mixed, and red for negative/validation-failed—are reserved strictly for state and sentiment indicators.

```yaml
colors:
  success: "#006648"
  on-success: "#FFFFFF"
  success-container: "#E2FFED"
  on-success-container: "#003826"
  warning: "#B45309"
  on-warning: "#FFFFFF"
  warning-container: "#FEF3C7"
  on-warning-container: "#78350F"
  light:
    primary: "#006648"
    on-primary: "#FFFFFF"
    primary-container: "#00825C"
    on-primary-container: "#E2FFED"
    secondary: "#426654"
    on-secondary: "#FFFFFF"
    secondary-container: "#C3ECD5"
    on-secondary-container: "#123728"
    tertiary: "#933E3A"
    on-tertiary: "#FFFFFF"
    tertiary-container: "#B25650"
    on-tertiary-container: "#FFF6F5"
    error: "#BA1A1A"
    on-error: "#FFFFFF"
    error-container: "#FFDAD6"
    on-error-container: "#93000A"
    background: "#FFFFFF"
    on-background: "#171D1A"
    surface: "#FFFFFF"
    surface-dim: "#E5E7EB"
    surface-bright: "#FFFFFF"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#F6F7F9"
    surface-container: "#F0F2F5"
    surface-container-high: "#E6E9ED"
    surface-container-highest: "#DFE4DE"
    on-surface: "#171D1A"
    surface-variant: "#E6E9ED"
    on-surface-variant: "#424844"
    outline: "#6E7A72"
    outline-variant: "#D5DBE0"
    inverse-surface: "#171D1A"
    inverse-on-surface: "#F6F7F9"
    inverse-primary: "#74DAAD"
    shadow: "#000000"
    scrim: "#000000"
```

## Typography

Clear, scannable fintech typography pairing **Alatsi** for crisp geometric headings with **Instrument Sans** for high-legibility UI copy, tables, and body text, and **Source Code Pro** for tabular metrics and week identifiers.

```yaml
typography:
  display-lg:
    fontFamily: "Alatsi"
    fontSize: 36px
    fontWeight: 400
    lineHeight: 42px
    letterSpacing: -0.5px
  display-lg-mobile:
    fontFamily: "Alatsi"
    fontSize: 28px
    fontWeight: 400
    lineHeight: 34px
    letterSpacing: -0.25px
  headline-lg:
    fontFamily: "Alatsi"
    fontSize: 24px
    fontWeight: 400
    lineHeight: 30px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "Alatsi"
    fontSize: 20px
    fontWeight: 400
    lineHeight: 26px
    letterSpacing: -0.15px
  title-lg:
    fontFamily: "Instrument Sans"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: -0.1px
  title-md:
    fontFamily: "Instrument Sans"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 22px
    letterSpacing: 0px
  body-lg:
    fontFamily: "Instrument Sans"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: 0px
  body-md:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Instrument Sans"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  label-md:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 16px
    letterSpacing: 0.2px
  label-sm:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 14px
    letterSpacing: 0.3px
  mono-md:
    fontFamily: "Source Code Pro"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
```

## Layout & Spacing

Desktop-first two-column workspace (`max-w-[1440px]`) with a main analytical column on the left and a sticky 340px–360px Publish panel pinned to the right on desktop (`lg:` and above), stacking cleanly below the main content on tablet (`768px`–`1023px`). Built on an 8px spacing grid with generous `24px` card padding and `24px`–`32px` section gaps.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 32px
  page-margin: 32px
```

## Elevation & Depth

Flat tonal layering with crisp 1px low-contrast outlines (`outline-variant`). Soft gray cards (`surface-container-low`) sit directly on the pure white `surface` without heavy drop shadows; modals and confirmation dialogs use a subtle elevated white surface (`surface-container-lowest`) over a `scrim` backdrop.

## Shapes

Generous, approachable rounded corners across all cards, buttons, pills, and data bars.

```yaml
rounded:
  sm: 6px
  DEFAULT: 10px
  md: 12px
  lg: 16px
  xl: 20px
  full: 9999px
```

## Motion & Micro-interaction

Crisp, immediate feedback on interactive controls (`120ms` ease-out) and smooth dialog transitions (`200ms`). No decorative looping animations; spinners rotate only during active publishing operations.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-exit:
    duration: 150ms
    delay: 0ms
    timingFunction: cubic-bezier(0.3, 0, 1, 1)
```

## Voice & Content Strategy

Direct, factual, internal product-ops tone. Sentence case for headings, buttons, and table headers. Action buttons use clear verb-first labels ("Save to Google Doc", "Create Gmail Draft", "Try again"). Numbers, ratings, and percentages use tabular numerals; user quotes are rendered verbatim without editing.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Modal** → `@components/modal.html` — `modal-standard`, `modal-alert`, `modal-drawer`
- **Skeleton** → `@components/skeleton.html` — `skeleton-text`, `skeleton-card`
- **Table** → `@components/table.html` — `table-standard`, `table-interactive`, `table-selectable`
