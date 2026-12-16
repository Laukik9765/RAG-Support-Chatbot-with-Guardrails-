---
title: Why did my card or net banking payment fail?
url: https://help.tiffinly.example/payments/card-netbanking-failure
category: payments
---

## Common card failure causes

Card payments fail most often due to expired OTPs, daily e-commerce transaction limits disabled in your bank app, insufficient funds, or an incorrect CVV. Under RBI guidelines, domestic cards must have **Online / E-commerce Transactions** enabled in your bank's mobile app.

## Saving cards safely (tokenization)

Tiffinly never stores your raw 16-digit card number or CVV. Saved cards use RBI-compliant network tokens. If your bank recently reissued your card, remove the old saved card under **Account > Payment Methods** and add the new one.

## Double charge on a single order

If you were charged twice for the same order ID, check **Orders > Payment Breakdown**. Any duplicate authorization is automatically voided within **48 hours** for UPI and **5 to 7 business days** for cards.
