# Tiffinly Support Desk — Design Plan

## 1. Palette (6 named hex colors)

- **Counter Slate (`#F3F5F4`)**: cool light-grey page canvas inspired by stainless-steel tiffin dispatch counters.
- **Ticket Paper (`#FFFFFF`)**: crisp white surface for the running delivery support slip.
- **Kitchen Ink (`#1C2420`)**: deep charcoal-green primary text (never pure `#000000` on `#FFFFFF`).
- **Tiffin Leaf (`#175B3A`)**: dark coriander green for the active desk header rule, primary send control, and verified answered-slip accents.
- **Ticket Amber (`#7A4B00`)** on **Stub Tint (`#FEF8EC`)**: warm mustard-amber border and text exclusively for human handoff ticket stubs.
- **Stamp Crimson (`#9E2A2B`)** on **Refusal Tint (`#FDF3F3`)**: muted stamp-ink red exclusively for refused or out-of-scope slips.

## 2. Typography and roles

- **Headings (`Bricolage Grotesque`, fallback `'Avenir Next', 'Segoe UI', sans-serif`)**: used only for the Tiffinly Support Desk masthead, admin page title, and section titles in sentence case.
- **Body & Ticket Entries (`IBM Plex Sans`, fallback `'Avenir Next', 'Helvetica Neue', sans-serif`)**: used for conversation entries, source stubs, form controls, and tabular metrics (`font-variant-numeric: tabular-nums`), keeping line length under 72 characters.

## 3. Layout concept and wireframe

The conversation renders as a single continuous kitchen delivery slip with perforated tear dividers between turns, attached source stubs under answered entries, and an always-visible "Talk to a person" control pinned in the desk bar.

```
+-------------------------------------------------------------------+
|  Tiffinly Support Desk        [Admin stats]   [Talk to a person]  |
+-------------------------------------------------------------------+
|  Running support slip                                             |
|  ---------------------------------------------------------------  |
|  Customer  14:18                                                  |
|  How long does a UPI refund take for a cancelled order?           |
|  - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - - -  |
|  Support reply [Answered]                                         |
|  Refunds to Tiffinly Wallet arrive in 15 minutes; UPI refunds     |
|  take 1 to 3 business days.                                       |
|    +-- Source stub -------------------------------------------+   |
|    | How do I get a refund for a cancelled order?             |   |
|    | https://help.tiffinly.example/refunds/cancelled-order    |   |
|    +----------------------------------------------------------+   |
|  ===============================================================  |
|  [ Ask about an order, refund, UPI failure, or delivery...     ]  |
|  [ Send ]                                  Enter sends, Shift+New |
+-------------------------------------------------------------------+
```

## 4. Three product-specific design principles

1. **Structural slip semantics**: Solid hairline rules separate customer requests, dashed tear-lines mark bot replies, an indented left-bordered stub holds the required help-center citation, and a notched amber ticket stub appears only on human handoff—every border encodes outcome state.
2. **Zero AI theatre**: No robot avatars, sparkle icons, "AI-powered" badges, or generic "How can I help you today?" greetings. The empty slip immediately lists concrete Tiffinly topics (delayed orders, failed UPI debits, missing items, GST invoices, and account OTP issues).
3. **One bold anchor, quiet surroundings**: The boldest visual element is the solid Tiffin Leaf top desk bar paired with the perforated paper slip column; buttons, inputs, and metric rows remain flat, rectangular (`2px` radius), and shadow-free.

## 5. Banned-list review and changes made

Reviewed against section 11.1: replaced initial middle-dot (`·`) timestamp separators and monospace ticket IDs (`IBM Plex Mono`) with plain space-separated `IBM Plex Sans` tabular numerals, and removed all card drop shadows and entrance slide-up animations so only new slip entries subtly appear when `prefers-reduced-motion` is off.
