# Transactions and accounts

## Transactions

One month across all accounts.

![Transactions](../assets/screenshots/transactions.png#only-light)
![Transactions](../assets/screenshots/transactions-dark.png#only-dark)

- **Statements ending this month**: each account's period, opening balance, money in, money out and closing balance,
  linking to the stored statement and its transactions.
- **Transactions posted in the month**, filtered by account and searched by description (case-insensitive; `%` and `_`
  are literal). Across all accounts, transfers between your own accounts appear on both sides; the page says so.

## Accounts { #accounts }

![Accounts](../assets/screenshots/accounts.png#only-light)
![Accounts](../assets/screenshots/accounts-dark.png#only-dark)

Each account has:

| Field | Meaning |
|---|---|
| Name | Anything you like, unique |
| Institution | The name statements are read as (for example *Maple Credit Union*); imports match on it |
| Type | Bank account or credit card. Can't change once statements are imported, since they were checked as that type |
| Owner | me, partner or joint |
| Last 4 digits | Optional. For banks that print sub-account numbers, the sub-account's ID; imports match on it |
| Savings account | Bank accounts only. Money moved into it counts as [moved into savings](cash-flow.md#saved), part of what you saved. Accounts named like *savings* or *money market* are savings accounts until you choose; the list shows them as *Savings* |

**Editing**: open an account and use *Edit this account*. The institution field suggests the exact names your configs
use. Never enter a full account number: only the last four digits are accepted.

The account page lists its imported statements with their periods and balances. A statement can be deleted (its
transactions go with it) and imported again later.
