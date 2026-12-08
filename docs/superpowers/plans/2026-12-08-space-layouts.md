# Space Layouts (Plans B and C) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans.

**Goal:** The page layouts of the approved canvas that a restyle alone cannot give, using only data the API returns.

**Spec:** https://claude.ai/artifact/GFPVkmf9JxQfBqn2FFHpPt

## Tasks

1. **B: side column.** `components/SideColumn.tsx` (`ReviewList`, `SupportCard`). Chat gets "Needs review" (the changes waiting for this person) and "Connect your AI" (not for viewers); Import gets "How it works". Hidden under 1300px, where the top bar's Review button already covers it.
2. **C: Chat header tiles.** `components/ChatTiles.tsx`: databases, waiting changes, AI connections (not for viewers). A failed request shows no tile, never an error. Hidden on phones.
3. **C: history timeline.** The three newest changes of the filtered list as a strip above it.
4. **C: overview gauges.** CSS arc over each Database overview stat.
