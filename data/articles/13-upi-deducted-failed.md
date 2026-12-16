---
title: Money deducted via UPI but order failed
url: https://help.tiffinly.example/payments/upi-deducted-order-failed
category: payments
---

## Why pending UPI payments happen

When a bank server times out between your UPI app and Tiffinly's payment gateway, the money may leave your bank account before Tiffinly receives confirmation. When confirmation fails, the order is not sent to the restaurant.

## Automatic reversal timeline

Unconfirmed UPI debits are automatically reversed by the payment gateway within **24 hours** (and at most **3 business days** depending on your bank's NPCI settlement cycle). You do not need to place a separate dispute request during the first 24 hours.

## What to do if the money is not back after 3 business days

Open **Account > Payments > Failed Transactions**, copy the 12-digit **UPI Reference ID (UTR)**, and contact us at `support@tiffinly.example` or tap **Talk to a person** in help chat so our billing team can trace the UTR with the gateway.
